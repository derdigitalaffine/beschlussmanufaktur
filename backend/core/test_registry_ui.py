from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django import forms
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse

from .models import Membership, Organization, OrganizationRelation, User


class RelationFixtureForm(forms.Form):
    target = forms.ChoiceField(label="Ziel", choices=[("other", "Andere Kommune")])
    reason = forms.CharField(label="Begründung")


@override_settings(SERVER_ROLE="internal")
class RegistryUITests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.context = SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt", advanced_enabled=True),
            role="organization_admin",
            get_role_display=lambda: "Organisationsverwaltung",
        )

    def render_registry(self, records=None, mandates=None, relations=None):
        request = self.factory.get("/stammdaten/")
        request.user = SimpleNamespace(
            is_authenticated=True, username="admin", first_name="Alex", advanced_mode=True,
        )
        request.resolver_match = resolve(request.path)
        request.session = {}
        request._messages = []
        values = {
            "context": self.context, "form": RelationFixtureForm(),
            "records": records or [], "mandates": mandates or [], "relations": relations or [],
            "tree": [SimpleNamespace(
                name="Musterstadt", primary_parent=None,
                get_kind_display=lambda: "Gemeinde",
            )],
        }
        with patch("core.shell.active_context", return_value=self.context):
            return render_to_string("registry.html", values, request=request)

    def test_section_navigation_targets_focusable_headings_without_losing_old_anchors(self):
        html = self.render_registry()
        for old_anchor, target in (
            ("organisationsstruktur", "structure-title"),
            ("stammdaten", "records-title"),
            ("besetzungen", "mandates-title"),
            ("beziehungen", "relations-title"),
        ):
            with self.subTest(section=old_anchor):
                self.assertEqual(html.count(f'id="{old_anchor}"'), 1)
                self.assertEqual(html.count(f'href="#{target}"'), 1)
                self.assertEqual(html.count(f'<h2 id="{target}" tabindex="-1">'), 1)

    def test_records_and_mandates_keep_edit_paths_and_validity(self):
        record = SimpleNamespace(
            pk=uuid4(), name="Bauausschuss", archived=True, starts_on=date(2023, 1, 1),
            ends_on=date(2025, 12, 31), get_kind_display=lambda: "Gremium",
        )
        mandate = SimpleNamespace(
            pk=uuid4(), committee="Gemeinderat", function="Mitglied",
            user=SimpleNamespace(get_full_name=lambda: "Person Beispiel", email="person@example.invalid"),
            person=None, faction="Testfraktion", starts_on=date(2024, 1, 1),
            ends_on=None, substitutes_for=None, archived=False,
        )
        relation = SimpleNamespace(
            pk=42, target=SimpleNamespace(name="Zweckverband Beispiel"),
            description="Interkommunale Aufgabe", responsibility="Verwaltung",
            starts_on=None, ends_on=None,
        )
        html = self.render_registry([record], [mandate], [relation])
        for text in (
            "Gremien &amp; Stammdaten", "Bauausschuss", "Historisch archiviert",
            "Gemeinderat", "Person Beispiel", "Besetzung erfasst",
            "Zweckverband Beispiel", "Beziehungen anzeigen und verwalten",
            "keine", "Körperschaft und Hauptzuordnung",
        ):
            self.assertIn(text, html)
        for kind, obj in (("record", record), ("mandate", mandate)):
            url = reverse("registry_edit", args=[kind, obj.pk])
            self.assertEqual(html.count(f'href="{url}"'), 1)
        self.assertIn(f'href="{reverse("relation_edit", args=[relation.pk])}"', html)
        self.assertIn('aria-label="Bauausschuss · Gremium · gültig ab 01.01.2023 · historisch archiviert"', html)
        self.assertIn('aria-label="Person Beispiel · Gemeinderat · Mitglied · Beginn 01.01.2024"', html)
        self.assertIn('aria-label="Beziehung bearbeiten: Zweckverband Beispiel"', html)
        self.assertIn('<time datetime="2025-12-31">31.12.2025</time>', html)
        self.assertIn('name="mode"', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertIn('id="beziehungen"', html)

    def test_same_person_mandate_links_are_distinguishable_and_labels_are_escaped(self):
        user = SimpleNamespace(get_full_name=lambda: 'Alex "Beispiel" & Co.', email="unused@example.invalid")
        shared = dict(user=user, function="Mitglied", person=None, faction=None,
                      ends_on=None, substitutes_for=None, archived=False)
        first = SimpleNamespace(pk=uuid4(), committee="Gemeinderat", starts_on=date(2024, 1, 1), **shared)
        second = SimpleNamespace(pk=uuid4(), committee="Bauausschuss", starts_on=date(2025, 6, 1), **shared)
        html = self.render_registry(mandates=[first, second])
        for obj, starts in ((first, "01.01.2024"), (second, "01.06.2025")):
            url = reverse("registry_edit", args=["mandate", obj.pk])
            self.assertEqual(html.count(f'href="{url}"'), 1)
            expected = f'aria-label="Alex &quot;Beispiel&quot; &amp; Co. · {obj.committee} · Mitglied · Beginn {starts}"'
            self.assertIn(expected, html)
        self.assertNotIn("unused@example.invalid", html)

    def test_empty_states_still_offer_create_actions_and_relation_form(self):
        html = self.render_registry()
        self.assertIn("Das Register ist noch leer", html)
        self.assertIn("Noch keine Besetzungen erfasst", html)
        self.assertIn("Bisher sind keine zusätzlichen Organisationsbeziehungen", html)
        self.assertIn("Ersten Datensatz anlegen", html)
        self.assertIn("Erste Besetzung hinzufügen", html)
        self.assertIn('name="target"', html)
        self.assertIn('name="reason"', html)


@override_settings(SERVER_ROLE="internal")
class RegistryRelationRecoveryTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Musterverwaltung", kind="association")
        self.target = Organization.objects.create(name="Beispielverband", kind="union")
        self.admin = User.objects.create_user(username="registry-admin", email="registry@example.invalid")
        member = Membership.objects.create(user=self.admin, organization=self.org, role="organization_admin")
        Membership.objects.create(user=self.admin, organization=self.target, role="organization_admin")
        self.client.force_login(self.admin)
        session = self.client.session
        session["context_id"] = str(member.pk)
        session.save()

    def test_invalid_relation_is_visible_in_simple_view_and_can_be_corrected(self):
        url = reverse("registry")
        clean = self.client.get(url)
        self.assertRegex(clean.content.decode(), r'<details class="[^"]*registry-relations"\s*>')
        self.assertNotContains(clean, "Die Beziehung wurde nicht hinzugefügt.")

        data = {"target": str(self.target.pk), "description": "Gemeinsame Verwaltung",
                "responsibility": "Musterstelle", "starts_on": "2030-07-14", "ends_on": "2030-07-12"}
        failed = self.client.post(url, data)
        self.assertContains(failed, 'href="#registry-relation-form"')
        self.assertContains(failed, "Die Beziehung wurde nicht hinzugefügt.")
        self.assertRegex(failed.content.decode(), r'<details class="[^"]*registry-relations"\s+open>')
        self.assertContains(failed, "Ungültiger Zeitraum.")
        self.assertContains(failed, 'value="Gemeinsame Verwaltung"')
        self.assertContains(failed, 'value="2030-07-12"')
        self.assertFalse(OrganizationRelation.objects.exists())

        data["ends_on"] = "2030-07-19"
        self.assertRedirects(self.client.post(url, data), url)
        relation = OrganizationRelation.objects.get(source=self.org, target=self.target)
        self.assertEqual(relation.ends_on, date(2030, 7, 19))
