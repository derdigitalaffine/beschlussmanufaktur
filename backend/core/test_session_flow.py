"""Walk the internal meeting with nine separate authenticated role sessions."""
import uuid
from django.test import Client, TestCase
from django.urls import reverse
from .models import User, Membership, Mandate, MeetingParticipant, Vote, Minutes
from .test_meetings import MeetingFixture


class SessionFlowTests(MeetingFixture, TestCase):
    def test_from_agenda_to_approved_minutes(self):
        clients = {}
        for role in ('clerk', 'chair', 'member', 'mayor', 'local_mayor',
                     'organization_admin', 'author', 'reviewer', 'release'):
            membership = Membership.objects.filter(role=role).first()
            if not membership:
                user = User.objects.create_user(username=role, email=role+'@example.org')
                membership = Membership.objects.create(user=user, organization=self.org, role=role)
                if role in ('mayor', 'local_mayor'):
                    Mandate.objects.create(committee=self.committee, term=self.term, function=self.function,
                                           user=user, starts_on=self.term.starts_on, ends_on=self.term.ends_on)
            client = clients[role] = Client()
            client.force_login(membership.user)
            session = client.session
            session['context_id'] = str(membership.pk)
            session.save()

        def route(name):
            return reverse(name, args=[self.meeting.pk])

        def check_roles(*names):
            for role, client in clients.items():
                allowed = role in ('clerk', 'chair', 'member', 'mayor', 'local_mayor')
                for name in names:
                    with self.subTest(role=role, page=name):
                        page = client.get(route(name))
                        self.assertEqual(page.status_code, 200 if allowed else 403)
                        if not allowed:
                            self.assertNotContains(page, 'Radweg Nord', status_code=403)

        clerk = clients['clerk']
        self.meeting.refresh_from_db()
        response = clerk.post(route('meeting_agenda_new'), {
            'title': 'Radweg Nord', 'public': 'on', 'position': 1,
            'expected_version': self.meeting.version,
        })
        self.assertEqual(response.status_code, 302)
        item = self.meeting.items.get()
        self.invite()
        check_roles('meeting_detail', 'live_workspace')

        def submit(name, **values):
            page = clerk.get(route(name))
            self.meeting.refresh_from_db()
            response = clerk.post(route(name), {
                'expected_version': self.meeting.version, 'epoch': page.context['epoch'],
                'event_id': str(uuid.uuid4()), **values,
            })
            self.assertEqual(response.status_code, 302, response.context and response.context['error'])

        def live(kind, **values):
            submit('live_workspace', kind=kind, **values)

        live('claim')
        live('roster')
        person = MeetingParticipant.objects.get(user=self.member)
        live('presence', participant_id=person.pk, present='true')
        live('begin')
        live('top', item_id=item.pk)
        live('text', item_id=item.pk, markdown='Beratung der Streckenführung')
        live('pause')
        self.assertNotContains(clerk.get(route('votes')), 'name="action" value="open"')
        live('resume')
        live('quorum', item_id=item.pk, confirmed='true', reason='Vorsitz hat festgestellt')
        submit('votes', action='open', wording='Radweg bauen', mode='named', rule='majority_cast')
        vote = Vote.objects.get()
        check_roles('live_workspace', 'votes')
        self.assertContains(clerk.get(route('live_workspace')), 'Abstimmung offen')
        self.assertNotContains(clerk.get(route('votes')), 'name="action" value="open"')
        for role in ('chair', 'mayor', 'local_mayor', 'clerk'):
            self.assertNotContains(clients[role].get(route('votes')), 'name="choice"')
        member = clients['member']
        page = member.get(route('votes'))
        self.assertContains(page, 'Bitte Stimme auswählen')
        ballot = dict(action='cast', vote_id=vote.pk, request_id=page.context['request_id'])
        self.assertEqual(member.post(route('votes'), ballot).status_code, 200)
        self.assertFalse(vote.ballots.exists())
        self.assertEqual(member.post(route('votes'), dict(ballot, choice='Ja')).status_code, 302)
        self.assertContains(member.get(route('votes')), 'Ihre Stimme wurde erfasst')
        submit('votes', action='close', vote_id=vote.pk)
        self.assertContains(clerk.get(route('votes')), 'Mehrheit erreicht')
        submit('votes', action='confirm', vote_id=vote.pk, wording='Radweg bauen', reason='Angenommen')
        live('end')
        self.assertNotContains(clerk.get(route('live_workspace')), 'name="kind" value="claim"')
        self.assertNotContains(clients['chair'].get(route('minutes')), 'value="create"')
        self.meeting.refresh_from_db()
        self.assertEqual(clerk.post(route('minutes'), dict(action='create', meeting_version=self.meeting.version)).status_code, 302)
        minutes = Minutes.objects.get()
        self.assertIn('Beratung der Streckenführung', minutes.markdown)
        self.assertIn('Radweg bauen', minutes.markdown)
        self.assertNotIn('Radweg bauen', minutes.public_markdown)
        self.assertIn('Ja: 1', minutes.markdown)
        self.assertIn('Nicht abgegeben: 0', minutes.markdown)
        pending = clerk.post(route('minutes'), dict(action='scribe_check', version=minutes.version,
                             markdown='Noch nicht gespeichert', public_markdown=minutes.public_markdown, kind=minutes.kind))
        self.assertContains(pending, 'zuerst die geänderte Fassung speichern')
        minutes.refresh_from_db()
        self.assertEqual(minutes.state, 'draft')
        for role, action in [('clerk', 'scribe_check'), ('chair', 'chair_check')]:
            response = clients[role].post(route('minutes'), dict(action=action, version=minutes.version))
            self.assertEqual(response.status_code, 302)
            minutes.refresh_from_db()
        self.assertEqual(minutes.state, 'approved')
        check_roles('minutes', 'votes', 'meeting_detail')
