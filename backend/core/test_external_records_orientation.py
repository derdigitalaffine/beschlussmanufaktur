"""Native protected registry list orientation; existing permission checks remain authoritative."""
from django.test import TestCase, override_settings
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import escape

from config.urls import urlpatterns as base_urlpatterns
from . import exchange_views, replica_views
from .models import AccessGrant, AuditEvent, ExchangeState, Membership, Organization, RegistryRecord, RemoteChange, User


# Exercise the real protected list view in the isolated database test processes.
urlpatterns = [
    path("vorlagen/", replica_views.documents, name="replica_documents"),
    path("unterlagen/", exchange_views.external_records, name="external_records"),
    path("unterlagen/<uuid:record_id>/vorschlag/", exchange_views.propose, name="propose"),
    *base_urlpatterns,
]


@override_settings(ROOT_URLCONF=__name__, SERVER_ROLE="protected")
class ExternalRecordOrientationTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        user = User.objects.create_user(username="synthetic-registry-reader", email="registry-reader@example.invalid")
        self.context = Membership.objects.create(organization=self.org, user=user, role="member")
        ExchangeState.objects.create(channel="protected", revision=1, received_at=timezone.now())
        self.client.force_login(user)
        session = self.client.session
        session["context_id"] = str(self.context.pk)
        session.save()

    def record(self, name, kind="committee", details="", archived=False, version=1, actions=()):
        obj = RegistryRecord.objects.create(organization=self.org, name=name, kind=kind,
            details=details, archived=archived, version=version)
        if actions:
            AccessGrant.objects.create(organization=self.org, membership=self.context,
                resource_kind="registry", resource_id=obj.pk, actions=list(actions), reason="Fiktive Zuweisung")
        return obj

    def snapshot(self):
        return list(RegistryRecord.objects.order_by("pk").values()), AuditEvent.objects.count(), RemoteChange.objects.count()

    def test_existing_readable_list_displays_only_applicable_actions_and_complete_descriptions(self):
        text = "Fiktiver Anfang & <Beispiel>\n" + "LangerText" * 180 + "\nFiktives Ende."
        read = self.record("Fiktiver Rat", details=text, version=7, actions=["read"])
        edit = self.record("Fiktiver Rat", kind="room", version=3, actions=["read", "edit"])
        second = self.record("Zweite fiktive Einheit", kind="unit", details="Weitere Beschreibung", actions=["read", "edit"])
        self.record("Nicht bereitgestellt A", actions=["edit"])
        self.record("Nicht bereitgestellt B")
        self.record("Nicht bereitgestellt C", archived=True, actions=["read", "edit"])
        before = self.snapshot()
        response = self.client.get(reverse("external_records"))
        self.assertEqual(response.status_code, 200)
        result = response.context["records"]
        self.assertEqual([r.pk for r in result], [read.pk, edit.pk, second.pk])
        self.assertEqual([r.may_propose for r in result], [False, True, True])
        self.assertContains(response, "Unterlagen im Überblick (3)")
        self.assertContains(response, "Eintrag 1 · Gremium · Fassung 7")
        self.assertContains(response, "Eintrag 2 · Raum · Fassung 3")
        self.assertContains(response, "Eintrag 3 · Organisationseinheit · Fassung 1")
        self.assertContains(response, "Nur lesen · kein Vorschlagsrecht in diesem Arbeitskontext", count=1)
        self.assertNotContains(response, f'href="{reverse("propose", args=[read.pk])}"')
        self.assertContains(response, f'href="{reverse("propose", args=[edit.pk])}"', count=1)
        self.assertContains(response, f'href="{reverse("propose", args=[second.pk])}"', count=1)
        self.assertContains(response, "Änderung zu Eintrag 2 vorschlagen: Fiktiver Rat")
        self.assertContains(response, "Änderung zu Eintrag 3 vorschlagen: Zweite fiktive Einheit")
        self.assertContains(response, "Beschreibung zu Eintrag 1 lesen")
        self.assertContains(response, "Beschreibung zu Eintrag 3 lesen")
        self.assertContains(response, 'class="bm-external-record-description"', count=2)
        self.assertContains(response, str(escape("Fiktiver Anfang & <Beispiel>")) + "<br>")
        self.assertContains(response, "LangerText" * 180)
        self.assertContains(response, "Fiktives Ende.")
        self.assertContains(response, "Keine Beschreibung hinterlegt.", count=1)
        self.assertNotContains(response, "Nicht bereitgestellt")
        self.assertContains(response, "ux-external-records.css")
        self.assertEqual(self.snapshot(), before)

    def test_readable_entry_without_active_edit_remains_read_only_and_empty_is_explicit(self):
        empty_before = self.snapshot()
        response = self.client.get(reverse("external_records"))
        self.assertContains(response, "Unterlagen im Überblick (0)")
        self.assertContains(response, "Derzeit keine freigegebenen Unterlagen")
        self.assertEqual(self.snapshot(), empty_before)
        obj = self.record("Fiktiver Leseeintrag", actions=["read"])
        AccessGrant.objects.create(organization=self.org, membership=self.context, resource_kind="registry",
            resource_id=obj.pk, actions=["edit"], reason="Fiktive beendete Zuweisung",
            revoked_at=timezone.now())
        before = self.snapshot()
        response = self.client.get(reverse("external_records"))
        self.assertContains(response, "Unterlagen im Überblick (1)")
        self.assertContains(response, "Nur lesen · kein Vorschlagsrecht in diesem Arbeitskontext")
        self.assertNotContains(response, f'href="{reverse("propose", args=[obj.pk])}"')
        self.assertEqual(self.snapshot(), before)
