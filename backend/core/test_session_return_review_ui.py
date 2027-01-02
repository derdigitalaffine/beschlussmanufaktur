from django.test import TestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone

from config.urls import urlpatterns as base_urlpatterns
from . import replica_views
from .models import AuditEvent, ExchangeState, Meeting, SessionReturn
from .test_meetings import MeetingFixture

# The test settings import the internal URL configuration once. Supply the
# existing protected navigation destination only for the protected render case.
urlpatterns = [*base_urlpatterns, path('vorlagen/', replica_views.documents, name='replica_documents')]


@override_settings(SERVER_ROLE="internal")
class SessionReturnReviewUITests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.meeting.leading_server = "protected"
        self.meeting.version = 3
        self.meeting.save(update_fields=["leading_server", "version"])
        self.url = reverse("session_returns", args=[self.meeting.pk])

    def journal(self, state="pending", base_version=1, **values):
        return SessionReturn.objects.create(
            meeting=self.meeting, state=state, base_version=base_version,
            bundle={"state": "finished"}, digest="a" * 64,
            requested_by=self.clerk, context_id=self.c.pk, **values,
        )

    def snapshot(self):
        return (
            Meeting.objects.filter(pk=self.meeting.pk).values().get(),
            list(SessionReturn.objects.filter(meeting=self.meeting).order_by("pk").values()),
            list(AuditEvent.objects.order_by("pk").values()),
        )

    def card(self, response, journal):
        return response.content.decode().split(f'id="return-journal-{journal.pk}"', 1)[1].split("</article>", 1)[0]

    def test_rejected_review_retains_reason_only_at_same_open_journal(self):
        stale = self.journal()
        other = self.journal(base_version=2)
        before = self.snapshot()
        response = self.client.post(self.url, {
            "return_id": str(stale.pk), "reason": "Mein Grund <Beleg> zur erneuten Prüfung",
        })
        self.assertContains(response, "Rückgabe, Führerschaft oder Basisstand geändert")
        self.assertContains(response, "Der Genehmigungsgrund wurde nicht gespeichert.", count=1)
        self.assertContains(response, "Mein Grund &lt;Beleg&gt; zur erneuten Prüfung", count=1)
        failed = self.card(response, stale)
        untouched = self.card(response, other)
        self.assertIn('name="reason" required maxlength="1000"', failed)
        self.assertIn('name="reason" required maxlength="1000"', untouched)
        self.assertIn('>Mein Grund &lt;Beleg&gt; zur erneuten Prüfung</textarea>', failed)
        self.assertIn('maxlength="1000"', untouched)
        self.assertNotIn("Mein Grund", untouched)
        self.assertIn(f'name="return_id" value="{stale.pk}"', failed)
        self.assertIn(f'name="return_id" value="{other.pk}"', untouched)
        self.assertEqual(self.snapshot(), before)

    def test_rejected_old_form_for_accepted_journal_is_not_resubmittable(self):
        accepted = self.journal(state="accepted", reason="Gespeicherter Beschlussprüfgrund",
                                reviewed_by=self.clerk)
        pending = self.journal()
        before = self.snapshot()
        response = self.client.post(self.url, {
            "return_id": str(accepted.pk), "reason": "Nicht gespeicherter Altformulartext",
        })
        self.assertContains(response, "Als intern übernommen gespeichert")
        self.assertContains(response, "Gespeicherter Beschlussprüfgrund", count=1)
        card = self.card(response, accepted)
        self.assertIn("Nicht gespeicherter Eingabetext", card)
        self.assertIn("<pre>Nicht gespeicherter Altformulartext</pre>", card)
        self.assertNotIn('name="reason"', card)
        self.assertNotIn('name="return_id"', card)
        self.assertNotIn("Altformulartext", self.card(response, pending))
        self.assertEqual(self.snapshot(), before)

    def test_external_local_submission_does_not_claim_internal_acceptance(self):
        pending = self.journal()
        self.meeting.permission_snapshot = {str(self.c.pk): ["protocol"]}
        self.meeting.save(update_fields=["permission_snapshot"])
        # A protected working context requires a fresh synchronized snapshot.
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        with override_settings(SERVER_ROLE="protected", ROOT_URLCONF=__name__):
            response = self.client.get(self.url)
        self.assertContains(response, "Rückgabe lokal vorgelegt")
        self.assertContains(response, "Die lokale Vorlage allein belegt noch keine Übernahme im internen System.")
        self.assertContains(response, f'name="expected_version" value="{self.meeting.version}"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, f'name="return_id" value="{pending.pk}"')
