from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from .models import (
    AccessGrant, Consultation, Membership, Organization, RegistryRecord,
    ReviewStep, Template, TemplateKind, TemplateParticipant,
)
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class TemplateWorklistProjectionTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.kind = TemplateKind.objects.create(
            organization=self.org, name="Lesbare Vorlagenart",
            initial_markdown="Konfigurierte Vorgabe " * 4000,
            fields=[{"key": "extra", "label": "Zusatz"}],
        )
        self.unit = RegistryRecord.objects.create(
            organization=self.org, kind="unit", name="Fachbereich Bau",
            details="Interne Detailnotiz " * 90,
        )

    def row(self, subject, **kwargs):
        data = {
            "organization": self.org, "kind": self.kind, "author": self.clerk,
            "subject": subject, "markdown": "Interner Volltext " * 5000,
            "public_markdown": "Gesonderter Volltext " * 4500,
            "fields": {"extra": "Großes Zusatzfeld " * 200},
            "classification": "restricted", "unit": self.unit,
        }
        data.update(kwargs)
        return Template.objects.create(**data)

    def select_as(self, context):
        self.client.force_login(context.user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def get_worklist(self, params=None):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get("/vorlagen/", params or {})
        self.assertEqual(response.status_code, 200)
        # One root-table SELECT (not the existing review-step access queries,
        # which may separately join a full template). No deferred fetches.
        direct = [
            entry["sql"].lower() for entry in captured.captured_queries
            if 'from "core_template"' in entry["sql"].lower()
        ]
        self.assertEqual(len(direct), 1)
        projection = direct[0].split('from "core_template"', 1)[0]
        for field in ("id", "organization_id", "author_id", "kind_id", "unit_id",
                      "subject", "number", "reference", "classification",
                      "state", "version", "updated_at"):
            self.assertIn(f'"core_template"."{field}"', projection)
        for field in ("markdown", "public_markdown", "fields", "number_year",
                      "number_sequence", "published_version", "created_at"):
            self.assertNotIn(f'"core_template"."{field}"', projection)
        self.assertIn('"core_templatekind"."name"', projection)
        self.assertIn('"core_registryrecord"."name"', projection)
        self.assertIn('"core_registryrecord"."organization_id"', projection)
        for omitted in ('"core_templatekind"."initial_markdown"',
                        '"core_templatekind"."fields"', '"core_templatekind"."workflow"',
                        '"core_registryrecord"."details"', '"core_user".',
                        '"core_organization".'):
            self.assertNotIn(omitted, projection)
        self.assertIn("limit 500", direct[0])
        return response

    def test_large_candidates_render_exact_list_metadata_with_one_candidate_select(self):
        self.assertEqual(self.get_worklist().context["accessible_count"], 0)
        rows = [self.row("Vorlage 01", number="2027/001", reference="Bau & 01")]
        for amount in (1, 24):
            if amount == 24:
                rows.extend(self.row(f"Vorlage {i:02}", number=f"2027/{i:03}",
                                     reference=f"Bau & {i:02}") for i in range(2, 25))
            result = self.get_worklist()
            expected = list(Template.objects.filter(pk__in=[row.pk for row in rows]))
            self.assertEqual(list(result.context["objects"]), expected)
            self.assertEqual(result.context["accessible_count"], amount)
            self.assertContains(result, "Lesbare Vorlagenart", count=amount)
            self.assertContains(result, "Fachbereich Bau", count=amount)
            self.assertContains(result, "Aktenzeichen: Bau &amp; 01")
            self.assertNotContains(result, "Interner Volltext")
            self.assertNotContains(result, "Gesonderter Volltext")
            self.assertNotContains(result, "Großes Zusatzfeld")
            for row in rows:
                self.assertContains(result, f'href="/vorlagen/{row.pk}/"', count=1)
        for term in ("2027/001", "Bau & 01", "Vorlage 01"):
            result = self.get_worklist({"q": term})
            self.assertEqual(list(result.context["objects"]), [rows[0]])

    def test_actual_access_paths_preserve_visibility_counts_and_state_filter(self):
        # Independent actual access routes, not patched ACL decisions.
        author = Membership.objects.create(
            organization=self.org, user=self.chair, role="author",
        )
        reviewer = Membership.objects.create(
            organization=self.org, user=self.chair, role="reviewer",
        )
        own = self.row("Eigener Entwurf", author=self.chair, unit=None)
        review = self.row("Zugewiesene Prüfung", state="review", unit=None)
        ReviewStep.objects.create(
            template=review, version=review.version, name="Prüfung",
            group=1, role="reviewer", assigned=reviewer,
        )
        participant = self.row("Beteiligter Vorgang", unit=None)
        TemplateParticipant.objects.create(template=participant, membership=author, actions=["read"])
        unit_record = self.row("Fachbereichsvorgang")
        AccessGrant.objects.create(
            organization=self.org, membership=author, resource_kind="unit", resource_id=self.unit.pk,
            actions=["read"], reason="Synthetische Leseberechtigung",
        )
        ready = self.row("Mandatsvorlage", classification="committee", state="ready", unit=None)
        Consultation.objects.create(template=ready, committee=self.committee)
        hidden = self.row("Nicht lesbarer Vorgang", unit=None)
        expired = self.row("Abgelaufene Beteiligung", unit=None)
        TemplateParticipant.objects.create(
            template=expired, membership=author, actions=["read"],
            expires_at=timezone.now()-timezone.timedelta(days=1),
        )
        old_step = self.row("Historischer Prüfschritt", state="review", version=2, unit=None)
        ReviewStep.objects.create(
            template=old_step, version=1, name="Historische Prüfung",
            group=1, role="reviewer", assigned=reviewer,
        )
        other = Organization.objects.create(name="Andere Gemeinde", kind="municipality")
        other_kind = TemplateKind.objects.create(organization=other, name="Andere Art")
        outside = self.row("Fremde Körperschaft", organization=other, kind=other_kind, unit=None)
        cases = (
            (author, {own.pk, participant.pk, unit_record.pk}),
            (reviewer, {review.pk}),
            (self.m, {ready.pk}),
        )
        for context, expected in cases:
            with self.subTest(role=context.role):
                self.select_as(context)
                result = self.get_worklist()
                self.assertEqual({obj.pk for obj in result.context["objects"]}, expected)
                self.assertEqual(result.context["accessible_count"], len(expected))
                for obj in (hidden, expired, old_step, outside):
                    self.assertNotContains(result, obj.subject)
                if context == reviewer:
                    filtered = self.get_worklist({"state": "review", "q": "Prüfung"})
                    self.assertEqual(list(filtered.context["objects"]), [review])
                    self.assertEqual(filtered.context["accessible_count"], 1)
                hidden_search = self.get_worklist({"q": hidden.subject})
                self.assertEqual(hidden_search.context["accessible_count"], 0)
        for row in (own, review, participant, unit_record, ready):
            row.refresh_from_db()
            self.assertTrue(row.markdown.startswith("Interner Volltext"))
            self.assertTrue(row.public_markdown.startswith("Gesonderter Volltext"))
