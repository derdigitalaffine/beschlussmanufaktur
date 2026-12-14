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
