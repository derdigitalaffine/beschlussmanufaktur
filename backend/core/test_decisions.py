from django.test import TestCase
from django.core.exceptions import ValidationError,PermissionDenied
from .test_meetings import MeetingFixture
from .models import Vote,Decision,User,Membership
from .decision_views import update,access
class DecisionTests(MeetingFixture,TestCase):
    def setUp(self):
        super().setUp();item=self.item();self.invite();self.meeting.refresh_from_db();vote=Vote.objects.create(meeting=self.meeting,item=item,wording='Beschluss',mode='manual',state='confirmed',opened_version=self.meeting.version,result={'outcome':'accepted'})
        self.d=Decision.objects.create(vote=vote,wording='Straße sanieren',result=vote.result,chair_confirmation='Vorsitz festgestellt',confirmed_by=self.clerk)
        self.staff=User.objects.create_user(username='staff',email='staff@example.org');self.a=Membership.objects.create(organization=self.org,user=self.staff,role='author')
    def act(self,action,context=None,**kw):
        self.d.refresh_from_db();return update(context or self.c,self.d.pk,self.d.version,action,**kw)
    def test_assignment_progress_confirmation(self):
        self.assertFalse(access(self.a,self.d));self.act('assign',responsible=self.staff);self.d.refresh_from_db();self.assertTrue(access(self.a,self.d))
        self.act('progress',self.a,progress='Auftrag erteilt');self.act('complete',self.a,progress='Fertig')
        with self.assertRaises(PermissionDenied):self.act('close',self.a,progress='Geprüft')
        self.act('close',progress='Abnahme geprüft');self.d.refresh_from_db();self.assertEqual(self.d.status,'closed');self.assertEqual(self.d.updates.count(),4)
    def test_knowledge_no_task(self):self.act('not_required',progress='Nur Kenntnisnahme');self.d.refresh_from_db();self.assertEqual(self.d.status,'not_required')
    def test_member_cannot_edit(self):
        with self.assertRaises(PermissionDenied):self.act('progress',self.m,progress='x')
    def test_stale_progress_conflicts(self):
        old=self.d.version;self.act('assign',responsible=self.staff)
        with self.assertRaises(ValidationError):update(self.a,self.d.pk,old,'progress','Stale')
    def test_assignment_does_not_grant_other_meeting_access(self):
        self.act('assign',responsible=self.staff)
        from .meetings_service import meeting_access
        self.assertFalse(meeting_access(self.a,'private',self.meeting))
    def test_revocation_removes_task_access(self):
        self.act('assign',responsible=self.staff)
        from django.utils import timezone
        self.a.revoked_at=timezone.now();self.a.save();self.assertFalse(access(self.a,self.d))
    def test_views(self):
        self.assertContains(self.client.get('/beschluesse/'),'Straße sanieren');self.assertContains(self.client.get(f'/beschluesse/{self.d.pk}/'),'Beschlusswortlaut')

    def test_stale_close_restores_only_the_failed_review_form(self):
        self.act('complete', progress='Ausführung dokumentiert')
        self.d.refresh_from_db()
        current=self.d.version
        response=self.client.post(f'/beschluesse/{self.d.pk}/', {
            'version':current-1, 'action':'close', 'progress':'Prüfvermerk nur für den Abschluss',
        })
        self.assertContains(response,'Änderung nicht übernommen.')
        self.assertContains(response,'id="decision-close-section" open')
        self.assertContains(response,'required>Prüfvermerk nur für den Abschluss</textarea>',count=1)
        self.assertContains(response,'rows="6" maxlength="100000">Ausführung dokumentiert</textarea>')
        self.assertNotContains(response,'id="decision-not-required-section" open')
        self.d.refresh_from_db()
        self.assertEqual(self.d.version,current)
        self.assertEqual(self.d.status,'reported')
        self.assertEqual(self.d.updates.count(),1)

    def test_stale_review_text_remains_readable_when_action_is_no_longer_available(self):
        self.act('complete',progress='Ausführung dokumentiert')
        self.d.refresh_from_db()
        reported_version=self.d.version
        self.act('close',progress='Zwischenzeitlich bestätigt')
        response=self.client.post(f'/beschluesse/{self.d.pk}/', {
            'version':reported_version,'action':'close','progress':'Mein noch ungespeicherter Kommentar',
        })
        self.assertContains(response,'Nicht gespeicherter Eingabetext')
        self.assertContains(response,'Mein noch ungespeicherter Kommentar',count=1)
        self.assertNotContains(response,'id="decision-reopen-section" open')
        self.d.refresh_from_db()
        self.assertEqual(self.d.status,'closed')
        self.assertEqual(self.d.updates.count(),2)

    def test_return_after_successful_update_keeps_only_original_list_filters(self):
        from urllib.parse import parse_qs, urlsplit
        from django.utils import timezone
        from django.urls import reverse

        self.act('assign',responsible=self.staff)
        self.d.refresh_from_db()
        detail_path = reverse('decision', args=[self.d.pk])
        suffix = '?from_list=1&q=Stra%C3%9Fe&state=open&focus=mine&page=2&next=https%3A%2F%2Fexample.test'
        filtered_detail = self.client.get(detail_path + suffix)
        self.assertContains(filtered_detail,
            'href="/beschluesse/?q=Stra%C3%9Fe&amp;state=open&amp;focus=mine&amp;page=2#decisions-title"')
        self.assertNotContains(filtered_detail, 'example.test')
        response = self.client.post(detail_path + suffix,
            {'version': self.d.version, 'action': 'progress', 'progress': 'Synthetischer Zwischenstand'})
        self.assertEqual(response.status_code, 302)
        link = urlsplit(response['Location'])
        self.assertEqual(link.path, detail_path)
        self.assertEqual(parse_qs(link.query),
            {'from_list': ['1'], 'q': ['Straße'], 'state': ['open'], 'focus': ['mine'], 'page': ['2']})
        self.assertContains(self.client.get(response['Location']), 'Zur vorherigen Ergebnisliste')
        self.d.refresh_from_db()
        self.assertEqual(self.d.status, 'in_progress')
        self.assertEqual(self.d.updates.count(), 2)
        direct = self.client.get(detail_path + '?q=keine+Rueckkehr&page=2')
        self.assertContains(direct, 'href="/beschluesse/">← Beschlusskontrolle')
        self.client.force_login(self.staff)
        session = self.client.session
        session['context_id'] = str(self.a.pk)
        session.save()
        self.a.revoked_at = timezone.now()
        self.a.save()
        self.assertEqual(self.client.get(detail_path + suffix).status_code, 403)

    def test_return_pending_and_protected_leader_hide_write_actions(self):
        from django.test import override_settings
        with override_settings(SERVER_ROLE='internal'):
            before = self.d.version
            url = f'/beschluesse/{self.d.pk}/'
            for leader, state in [('internal','return_pending'), ('protected','live')]:
                with self.subTest(leader=leader, state=state):
                    self.meeting.leading_server = leader
                    self.meeting.state = state
                    self.meeting.save(update_fields=['leading_server','state'])
                    response = self.client.get(url)
                    self.assertContains(response, 'hier derzeit nur lesbar')
                    self.assertNotContains(response, 'name="action"')
                    for payload in ({'action':'progress','progress':'Nicht gespeichert'},
                                    {'action':'assign'}, {'action':'assign','responsible':'unavailable'},
                                    {'action':'assign','responsible':''}):
                        result = self.client.post(url, {'version':before, **payload})
                        self.assertEqual(result.status_code, 403)
                    self.d.refresh_from_db()
                    self.assertEqual(self.d.version, before)
                    self.assertEqual(self.d.updates.count(), 0)

    def test_assignment_options_are_active_unique_people(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import Organization
        now = timezone.now()
        another = Membership.objects.create(organization=self.org,user=self.staff,role='reviewer')
        inactive = User.objects.create_user(username='inactive',email='inactive@example.org',is_active=False)
        Membership.objects.create(organization=self.org,user=inactive,role='author')
        stale = User.objects.create_user(username='stale',email='stale@example.org')
        Membership.objects.create(organization=self.org,user=stale,role='author',revoked_at=now)
        expired = User.objects.create_user(username='expired',email='expired@example.org')
        Membership.objects.create(organization=self.org,user=expired,role='author',starts_at=now-timedelta(days=2),ends_at=now-timedelta(days=1))
        future = User.objects.create_user(username='future',email='future@example.org')
        Membership.objects.create(organization=self.org,user=future,role='author',starts_at=now+timedelta(days=1))
        other = Organization.objects.create(name='Andere Gemeinde',kind='municipality')
        outsider = User.objects.create_user(username='outside',email='outside@example.org')
        Membership.objects.create(organization=other,user=outsider,role='author')
        self.act('assign',responsible=self.staff)
        response = self.client.get(f'/beschluesse/{self.d.pk}/')
        self.assertEqual(response.status_code, 200)
        choices = response.context['memberships']
        self.assertEqual({m.user_id for m in choices},{self.clerk.pk,self.staff.pk})
        self.assertEqual(len(choices),2)
        staff_choice = next(m for m in choices if m.user_id==self.staff.pk)
        self.assertIn(staff_choice.pk,(self.a.pk,another.pk))
        self.assertContains(response, f'value="{staff_choice.pk}" selected', count=1)

    def test_unavailable_assignment_cannot_be_implicitly_removed(self):
        from django.utils import timezone
        self.act('assign',responsible=self.staff)
        self.d.refresh_from_db()
        self.a.revoked_at = timezone.now()
        self.a.save()
        url = f'/beschluesse/{self.d.pk}/'
        response = self.client.get(url)
        self.assertContains(response,'value="unavailable" selected')
        self.assertContains(response,'nicht mehr zuweisbar')
        self.assertContains(response,'reinen Friständerung')
        before = (self.d.version,self.d.responsible_id,self.d.due_on,self.d.updates.count())
        for data in ({},{'responsible':'unavailable'}):
            result = self.client.post(url,{'version':before[0],'action':'assign','due_on':'2027-01-15',**data})
            self.assertContains(result,'Bitte wählen Sie ausdrücklich')
            self.d.refresh_from_db()
            self.assertEqual((self.d.version,self.d.responsible_id,self.d.due_on,self.d.updates.count()),before)
        result = self.client.post(url,{'version':before[0],'action':'assign','responsible':''})
        self.assertEqual(result.status_code,302)
        self.d.refresh_from_db()
        self.assertIsNone(self.d.responsible_id)
        self.assertEqual(self.d.version,before[0]+1)

    def test_rejected_post_rereads_current_fassung_after_interleaved_close(self):
        from unittest.mock import patch
        self.act('complete', progress='Ausführung dokumentiert')
        self.d.refresh_from_db()
        version=self.d.version
        original_update=update
        def interleaved(*args, **kwargs):
            original_update(self.c,self.d.pk,version,'close',progress='Zwischenzeitlich bestätigt')
            return original_update(*args,**kwargs)
        with patch('core.decision_views.update',side_effect=interleaved):
            response=self.client.post(f'/beschluesse/{self.d.pk}/', {
                'version':version,'action':'close','progress':'Mein ungespeicherter Prüfvermerk',
            })
        self.assertContains(response,'Änderung nicht übernommen.')
        self.assertContains(response,'Zwischenzeitlich bestätigt')
        self.assertContains(response,f'name="version" type="hidden" value="{version+1}"')
        self.assertNotContains(response,f'name="version" type="hidden" value="{version}"')
        self.assertNotContains(response,'value="close"')
        self.assertNotContains(response,'value="progress"')
        self.assertContains(response,'value="reopen"')
        self.assertContains(response,'Nicht gespeicherter Eingabetext')
        self.assertContains(response,'Mein ungespeicherter Prüfvermerk',count=1)
        self.d.refresh_from_db()
        self.assertEqual(self.d.version,version+1)
        self.assertEqual(self.d.status,'closed')
        self.assertEqual(self.d.progress,'Zwischenzeitlich bestätigt')
        self.assertEqual(self.d.updates.count(),2)

    def test_rejected_post_rechecks_read_access_after_validation_failure(self):
        from unittest.mock import patch
        from django.utils import timezone
        version=self.d.version
        def invalidated(*args, **kwargs):
            Membership.objects.filter(pk=self.c.pk).update(revoked_at=timezone.now())
            raise ValidationError('Synthetischer Konflikt nach Kontextwechsel')
        with patch('core.decision_views.update',side_effect=invalidated):
            response=self.client.post(f'/beschluesse/{self.d.pk}/', {
                'version':version,'action':'progress','progress':'Nicht übernehmen',
            })
        self.assertEqual(response.status_code,403)
        self.d.refresh_from_db()
        self.assertEqual(self.d.version,version)
        self.assertEqual(self.d.updates.count(),0)
