from datetime import UTC, datetime, timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import MailReceipt, Membership, Organization, User


@override_settings(SERVER_ROLE="internal")
class MailInboxOrientationTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Beispiel", kind="association")
        self.user = User.objects.create_user(username="verwaltung", email="verwaltung@example.test")
        self.context = Membership.objects.create(user=self.user, organization=self.org,
                                                  role="organization_admin")
        self.client.force_login(self.user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()

    def make_receipt(self, uid, **values):
        entry = MailReceipt.objects.create(
            organization=self.org, mailbox="example", uidvalidity=1, uid=uid, **values,
        )
        start = datetime(2026, 12, 1, 10, tzinfo=UTC)
        MailReceipt.objects.filter(pk=entry.pk).update(received_at=start-timedelta(minutes=uid))
        return entry

    def test_worklist_has_clear_categories_action_context_and_actual_page_ranges(self):
        report = self.make_receipt(1, category="delivery_report", subject="Gleicher Betreff",
                                   sender="Absender", preview="Beispiel <Anlage>")
        ordinary = self.make_receipt(2, category="unassigned", subject="Gleicher Betreff",
                                     sender="Absender", preview="Weitere Vorschau")
        oversized = self.make_receipt(3, category="too_large", subject="", sender="", preview="")
        reviewed = self.make_receipt(4, category="unassigned", subject="Geprüfter Eingang",
                                    preview="", reviewed_at=timezone.now(), reviewed_by=self.user)
        unknown = self.make_receipt(5, category="legacy", subject="Alte Kategorie", preview="")
        for i in range(6, 23):
            self.make_receipt(i, category="unassigned", subject=f"Nachricht {i}")
        other = Organization.objects.create(name="Andere Gemeinde", kind="association")
        MailReceipt.objects.create(organization=other, mailbox="other", uidvalidity=1,
                                   uid=1, category="unassigned", subject="Nicht im Arbeitskontext")
        url = reverse("mail_inbox")
        with timezone.override("Europe/Berlin"):
            response = self.client.get(url)
        self.assertContains(response, "Eingänge 1–20 von 22", count=1)
        self.assertContains(response, 'href="?page=2#inbox-title"', count=1)
        self.assertContains(response, "Ein Zustellbericht ist für sich allein kein bestätigter Versand- oder Zugangsnachweis.")
        self.assertContains(response, "<dd>Zustellbericht</dd>", count=1, html=True)
        self.assertContains(response, "<dd>Nicht zugeordnete Nachricht</dd>", html=True)
        self.assertContains(response, "<dd>Empfangsgrenze überschritten</dd>", count=1, html=True)
        self.assertContains(response, "<dd>Weitere Kategorie: legacy</dd>", count=1, html=True)
        self.assertContains(response, "Ohne Betreff")
        self.assertContains(response, "Absender nicht erfasst")
        self.assertContains(response, "Beispiel &lt;Anlage&gt;")
        self.assertContains(response, "Gespeicherte Textvorschau (höchstens 4000 Zeichen), keine vollständige Nachricht.", count=2)
        self.assertContains(response, "Keine Textvorschau erfasst: Die Nachricht überschreitet die Empfangsgrenze.", count=1)
        self.assertNotContains(response, "Nicht im Arbeitskontext")
        for position, entry in enumerate((report, ordinary), 1):
            pk = entry.pk
            self.assertContains(response, f'id="mail-position-{pk}">Eingang {position}</span>', count=1)
            for action in ("preview", "review"):
                self.assertContains(response,
                    f'aria-labelledby="mail-{action}-{pk} mail-heading-{pk} mail-position-{pk}"',
                    count=1)
            self.assertContains(response, f'name="receipt" value="{pk}"', count=1)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        for entry in (oversized, reviewed, unknown):
            self.assertNotContains(response, f'id="mail-preview-{entry.pk}"')
        self.assertNotContains(response, f'name="receipt" value="{reviewed.pk}"')
        self.assertContains(response, '<time datetime="2026-12-01T10:59:00+01:00">01.12.2026, 10:59 Uhr</time>',
                            count=1, html=True)
        second = self.client.get(url, {"page": 2})
        self.assertContains(second, "Eingänge 21–22 von 22", count=1)
        self.assertContains(second, 'href="?page=1#inbox-title"', count=1)
        self.assertContains(second, 'id="inbox-title" tabindex="-1"', count=1)
        self.assertNotContains(second, f'id="mail-heading-{report.pk}"')

    def test_empty_inbox_has_no_result_count_or_review_action(self):
        response = self.client.get(reverse("mail_inbox"))
        self.assertContains(response, "Keine Eingänge", count=1)
        self.assertNotContains(response, "Eingänge 0")
        self.assertNotContains(response, "Als geprüft markieren")
