"""Real minutes transitions retain the existing appropriate meeting navigation."""
import re

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AuditEvent, MeetingGuest, Membership, Minutes, User
from .minutes_service import change, create
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class MeetingFollowupOrientationTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.detail_url = reverse("meeting_detail", args=[self.meeting.pk])
        self.minutes_url = reverse("minutes", args=[self.meeting.pk])
        self.list_url = reverse("meetings")

    def sign_in(self, user, context):
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def detail(self):
        response = self.client.get(self.detail_url)
        self.assertEqual(response.status_code, 200)
        return response

    def hero(self, response):
        html = response.content.decode(response.charset)
        return re.search(r'<div class="ui-hero-actions">(.*?)</div>', html, re.DOTALL).group(1)

    def stages(self, response):
        html = response.content.decode(response.charset)
        return re.search(r'<ol class="meeting-stages">(.*?)</ol>', html, re.DOTALL).group(1)

    def mark(self, response, stage):
        stages = self.stages(response)
        self.assertEqual(stages.count('aria-current="step"'), 1)
        self.assertRegex(stages, r'<li\s+aria-current="step">\s*<span class="meeting-stage-count">' + str(stage) + r'</span>')

    def assert_followup(self, state, label, has_minutes=True):
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.state, state)
        before = (self.meeting.version, Minutes.objects.count(), AuditEvent.objects.count())
        response = self.detail()
        self.assertEqual(response.context["obj"].ui_status, label)
        self.assertTrue(response.context["is_followup"])
        self.assertEqual(response.context["can_read_minutes"], has_minutes)
        self.mark(response, 4)
        hero = self.hero(response)
        if has_minutes:
            self.assertIn(f'href="{self.minutes_url}" class="ui-button ui-button--primary"', hero)
            self.assertIn("Niederschrift öffnen", hero)
            self.assertContains(response, f'href="{self.minutes_url}"', count=2)
            self.assertEqual(self.client.get(self.minutes_url).status_code, 200)
        else:
            self.assertIn('href="#tagesordnung" class="ui-button ui-button--primary"', hero)
            self.assertNotContains(response, f'href="{self.minutes_url}"')
        listing = self.client.get(self.list_url, {"state": state})
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.context["state"], state)
        self.assertEqual([m.pk for m in listing.context["meetings"]], [self.meeting.pk])
        matching = [x for x in listing.context["state_filters"] if x["value"] == state]
        self.assertEqual(matching, [{"value": state, "label": label, "count": 1}])
        self.assertEqual(listing.context["meetings"][0].ui_status, label)
        self.meeting.refresh_from_db()
        self.assertEqual((self.meeting.version, Minutes.objects.count(), AuditEvent.objects.count()), before)

    def finished(self):
        # The existing synthetic meeting fixture uses the same successful
        # planning/invitation setup as the core minutes service tests.
        self.item()
        self.invite()
        self.meeting.refresh_from_db()
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["state"])

    def test_followup_through_real_create_checks_and_correction(self):
        initial = self.detail()
        self.assertIn("TOP hinzufügen", self.hero(initial))
        self.mark(initial, 1)
        self.finished()
        self.assert_followup("finished", "Beendet")
        minutes = create(self.c, self.meeting.pk, self.meeting.version)
        self.assert_followup("protocol_review", "Niederschrift in Bearbeitung")
        minutes.refresh_from_db()
        change(self.c, minutes.pk, minutes.version, "scribe_check")
        self.assert_followup("protocol_review", "Niederschrift in Bearbeitung")
        minutes.refresh_from_db()
        change(self.h, minutes.pk, minutes.version, "chair_check")
        self.assert_followup("approved", "Niederschrift genehmigt")
        self.sign_in(self.member, self.m)
        self.assert_followup("approved", "Niederschrift genehmigt")
        self.sign_in(self.clerk, self.c)
        minutes.refresh_from_db()
        self.assertIsNone(minutes.published_version)
        change(self.c, minutes.pk, minutes.version, "correct", "Fiktiver Korrekturgrund")
        self.assert_followup("protocol_review", "Niederschrift in Bearbeitung")

    def test_existing_public_only_guest_sees_stage_without_private_minutes_links(self):
        self.finished()
        guest = User.objects.create_user(username="synthetic-public-guest", email="public-guest@example.invalid")
        guest_context = Membership.objects.create(
            user=guest, organization=self.org, role="member",
        )
        MeetingGuest.objects.create(meeting=self.meeting, membership=guest_context,
                                    expires_at=timezone.now() + timezone.timedelta(days=1), private=False)
        self.sign_in(guest, guest_context)
        self.assert_followup("finished", "Beendet", has_minutes=False)
        self.sign_in(self.clerk, self.c)
        minutes = create(self.c, self.meeting.pk, self.meeting.version)
        self.sign_in(guest, guest_context)
        self.assert_followup("protocol_review", "Niederschrift in Bearbeitung", has_minutes=False)
        minutes.refresh_from_db()
        self.assertIsNone(minutes.published_version)
