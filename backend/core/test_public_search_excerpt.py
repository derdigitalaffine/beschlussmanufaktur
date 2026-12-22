from unittest.mock import patch
from uuid import uuid4
from django.test import TestCase, override_settings
from core import public_portal
from core.models import PortalConfiguration, PublicRecord


@override_settings(ROOT_URLCONF='core.test_public_portal', SERVER_ROLE='public', ALLOWED_HOSTS=['public.test'])
class HitContextTests(TestCase):
    def setUp(self):
        self.org=uuid4()
        hidden=uuid4()
        PortalConfiguration.objects.create(organization_id=self.org,domains=['public.test'],organizations=[str(self.org)])
        self.deep=self.record('Tiefe Fundstelle','Neutraler Anfang. '*180+'\n\n**Suchmarke** und Schluss.')
        self.title=self.record('Suchmarke nur im Titel','Neutraler lesbarer Anfang.')
        self.limit=self.record('Zu langer Text', 'Neutraler Anfang. '*800+' Suchmarke')
        self.url=self.record('Suchmarke im Linkziel','[Nur sichtbare Beschriftung](https://beispiel.test/Suchmarke)')
        self.foreign=self.record('Suchmarke fremde Körperschaft','Nicht in dieser Instanz',org=hidden)
    def record(self,title,body,org=None):
        return PublicRecord.objects.create(id=uuid4(),organization_id=org or self.org,kind='minutes',title=title,body=body)
    def test_selected_visible_hits_and_label(self):
        response=self.client.get('/',{'q':'Suchmarke','art':'minutes'},HTTP_HOST='public.test')
        self.assertEqual(response.status_code,200)
        rows={o.pk:o for o in response.context['page'].object_list}
        self.assertEqual(set(rows),{self.deep.pk,self.title.pk,self.limit.pk,self.url.pk})
        self.assertIn('Suchmarke und Schluss.',rows[self.deep.pk].search_excerpt)
        self.assertTrue(rows[self.deep.pk].match_excerpt.startswith('…'))
        self.assertLessEqual(len(rows[self.deep.pk].search_excerpt),240)
        for rec in (self.title,self.limit,self.url):
            self.assertEqual(rows[rec.pk].match_excerpt,'')
        self.assertNotContains(response,'https://beispiel.test/Suchmarke')
        self.assertContains(response,'<strong>Fundstelle:</strong>',count=1)
        self.assertContains(response,'<strong>Textanfang:</strong>',count=3)
        self.assertNotContains(response,self.foreign.title)
    def test_work_is_bounded_and_no_extra_renderer_without_term(self):
        with patch.object(public_portal,'render_markdown',wraps=public_portal.render_markdown) as render:
            self.assertEqual(public_portal._public_match_excerpt('Text'*3200,'Text'),'')
            self.assertEqual(public_portal._public_match_excerpt('Text',''),'')
            self.assertEqual(public_portal._public_match_excerpt('Text','nur aus Titel'),'')
            self.assertEqual(render.call_count,0)
        text=public_portal._public_match_excerpt('erst '*90+'A'*200+' Ende'*60,'a'*200)
        self.assertIn('A'*200,text)
        self.assertLessEqual(len(text),240)
    def test_phrase_is_literal_and_special_characters_safe(self):
        query='a.b & C'
        self.assertIn(query,public_portal._public_match_excerpt('Vorab '*70+query+' danach',query))
        self.assertFalse(public_portal._public_match_excerpt('abc & C',query))

    def test_page_render_budget_preserves_selection_and_resets_on_next_page(self):
        for prior in (self.deep, self.title, self.limit, self.url):
            prior.delete()
        body = 'Neutral. ' * 1327 + '**Suchmarke**'
        self.assertTrue(11_900 < len(body) <= 12_000)
        for i in range(25):
            self.record(f'Dokument {i:02d}', body)
        self.record('Suchmarke anderer Host', body, org=uuid4())
        query = {'q': 'Suchmarke', 'art': 'minutes'}
        with patch.object(public_portal, '_render_to_excerpt_text', wraps=public_portal._render_to_excerpt_text) as render:
            first = self.client.get('/', query, HTTP_HOST='public.test')
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.context['page'].paginator.count, 25)
            self.assertEqual(len(first.context['page'].object_list), 20)
            self.assertContains(first, '<strong>Fundstelle:</strong>', count=2)
            self.assertContains(first, '<strong>Textanfang:</strong>', count=18)
            self.assertNotContains(first, 'Suchmarke anderer Host')
            self.assertEqual([len(c.args[0]) for c in render.call_args_list if c.args[0] == body], [len(body)] * 2)
            render.reset_mock()
            second = self.client.get('/', {**query, 'page': 2}, HTTP_HOST='public.test')
            self.assertEqual(second.status_code, 200)
            self.assertEqual(len(second.context['page'].object_list), 5)
            self.assertContains(second, '<strong>Fundstelle:</strong>', count=2)
            self.assertContains(second, '<strong>Textanfang:</strong>', count=3)
            self.assertEqual([len(c.args[0]) for c in render.call_args_list if c.args[0] == body], [len(body)] * 2)

    def test_raw_miss_does_not_consume_render_budget(self):
        from types import SimpleNamespace
        bodies = [
            'Neutral. ' * 1327, 'Neutral. ' * 1327,
            'Nur Titel', 'vorher ' * 100 + '**Suchmarke**',
        ]
        rows = [SimpleNamespace(body=body) for body in bodies]
        public_portal._add_search_excerpts(rows, 'Suchmarke')
        self.assertFalse(any(row.match_excerpt for row in rows[:-1]))
        self.assertIn('Suchmarke', rows[-1].match_excerpt)
