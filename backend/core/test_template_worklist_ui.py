from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve

from .models import Membership, Organization, Template, TemplateKind
from .template_views import index
from .test_meetings import MeetingFixture


def template_row(subject, state):
    return SimpleNamespace(
        pk=uuid4(), subject=subject, state=state,
        kind=SimpleNamespace(name="Beschlussvorlage"), number="",
        version=2, updated_at=datetime(2026, 11, 6, tzinfo=timezone.utc),
        unit=None, get_classification_display=lambda: "Verwaltungsintern",
    )


@override_settings(SERVER_ROLE="internal")
class TemplateWorklistUITests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.context = SimpleNamespace(
            role="reviewer",
            organization=SimpleNamespace(name="Musterstadt"),
            get_role_display=lambda: "Prüfende Person",
        )

    def render_page(self, query, rows, allowed=None):
        request = self.factory.get("/vorlagen/", query)
        request.user = SimpleNamespace(is_authenticated=True, first_name="Pat", username="tester")
        request.resolver_match = resolve("/vorlagen/")
        request.session = {}
        request._messages = []
        with (
            patch("core.template_views.active_context", return_value=self.context),
            patch("core.shell.active_context", return_value=self.context),
            patch("core.template_views.template_access", side_effect=lambda ctx, action, row: allowed is None or row in allowed),
            patch("core.template_views.Template.objects.select_related") as queryset,
            patch("core.template_views.Notification.objects.filter") as notifications,
        ):
            queryset.return_value.filter.return_value.__getitem__.return_value = rows
            notifications.return_value.order_by.return_value.__getitem__.return_value = []
            return index(request)

    def test_filter_only_renders_readable_review_documents(self):
        review = template_row("Prüfungsbedürftiger Vorgang", "review")
        draft = template_row("Interner Entwurf", "draft")
        hidden = template_row("Vertraulich versteckt", "review")
        response = self.render_page({"q": "Vorgang", "state": "review"}, [review, draft, hidden], [review, draft])
        html = response.content.decode("utf-8")
        self.assertContains(response, "Prüfungsbedürftiger Vorgang")
        self.assertContains(response, "In Prüfung")
        self.assertNotIn("Interner Entwurf", html)
        self.assertNotIn("Vertraulich versteckt", html)
        self.assertIn('value="review" selected', html)
        self.assertIn("1 Vorlage angezeigt · Bearbeitungsstand: In Prüfung", html)

    def test_result_has_a_single_named_open_link_and_retains_status(self):
        row = template_row("Sachstand zur barrierefreien Haltestelle", "review")
        response = self.render_page({}, [row])
        results = response.content.decode().split('aria-labelledby="template-results"', 1)[1].split('</section>', 1)[0]
        self.assertEqual(results.count(f'href="/vorlagen/{row.pk}/"'), 1)
        self.assertIn(row.subject, results)
        self.assertIn("Vorgang öffnen", results)
        self.assertIn("In Prüfung", results)
        self.assertIn("Fassung 2", results)

    def test_empty_list_shows_one_create_link_only_for_an_author(self):
        self.context.role = "author"
        empty = self.render_page({}, [])
        self.assertContains(empty, 'href="/vorlagen/neu/"', count=1)
        self.assertContains(empty, "Neue Vorlage erstellen")
        self.assertContains(empty, "Keine passenden Vorlagen")
        self.context.role = "reviewer"
        self.assertNotContains(self.render_page({}, []), 'href="/vorlagen/neu/"')

    def test_unknown_state_uses_valid_default_without_hidden_matches(self):
        draft = template_row("Ein erlaubter Entwurf", "draft")
        response = self.render_page({"state": "not-a-state"}, [draft])
        self.assertContains(response, "Ein erlaubter Entwurf")
        self.assertContains(response, "Entwurf")
        self.assertNotContains(response, "Bearbeitungsstand:")

    def test_search_and_empty_result_recovery_land_on_focusable_results(self):
        response = self.render_page({"q": "Brücke & Rathaus", "state": "review"}, [])
        self.assertContains(response, 'action="/vorlagen/#template-results"')
        self.assertContains(response, 'id="template-results" tabindex="-1"')
        self.assertContains(response, 'href="/vorlagen/#template-results"', count=2)
        self.assertContains(response, "Keine passenden Vorlagen")
        reset = self.render_page({}, [])
        self.assertNotContains(reset, "Alle zugänglichen Vorlagen ansehen")

    def test_empty_result_can_remove_only_status_without_losing_search(self):
        for state in ("review", "draft", ""):
            for query in ("", "Brücke & Rathaus #2", "A+B/2027"):
                with self.subTest(state=state, query=query):
                    response = self.render_page({"q": query, "state": state}, [])
                    empty = response.content.decode().split('class="ui-empty"', 1)[1].split('</div>', 1)[0]
                    if state and query:
                        encoded = {"Brücke & Rathaus #2": "Br%C3%BCcke+%26+Rathaus+%232", "A+B/2027": "A%2BB%2F2027"}[query]
                        self.assertIn(f'href="/vorlagen/?q={encoded}#template-results"', empty)
                        self.assertIn("Alle Bearbeitungsstände zur Suche anzeigen", empty)
                    else:
                        self.assertNotIn("Alle Bearbeitungsstände zur Suche anzeigen", empty)
                    if state or query:
                        self.assertIn('href="/vorlagen/#template-results"', empty)
                    else:
                        self.assertNotIn('href="/vorlagen/#template-results"', empty)

    def test_missing_context_is_denied(self):
        request = self.factory.get("/vorlagen/")
        request.user = SimpleNamespace(is_authenticated=True)
        with patch("core.template_views.active_context", return_value=None):
            with self.assertRaises(PermissionDenied):
                index(request)

    def test_search_is_scoped_to_current_organization_before_limit(self):
        row = template_row("Zugänglicher Vorgang", "draft")
        request = self.factory.get("/vorlagen/", {"q": "Vorgang"})
        request.user = SimpleNamespace(is_authenticated=True, first_name="Pat", username="tester")
        request.resolver_match = resolve("/vorlagen/")
        request.session = {}
        request._messages = []
        with (
            patch("core.template_views.active_context", return_value=self.context),
            patch("core.shell.active_context", return_value=self.context),
            patch("core.template_views.template_access", return_value=True),
            patch("core.template_views.Template.objects.select_related") as queryset,
            patch("core.template_views.Notification.objects.filter") as notifications,
        ):
            queryset.return_value.filter.return_value.__getitem__.return_value = [row]
            notifications.return_value.order_by.return_value.__getitem__.return_value = []
            response = index(request)
            self.assertContains(response, "Zugänglicher Vorgang")
            queryset.return_value.filter.assert_called_once_with(
                Q(subject__icontains="Vorgang") | Q(number__icontains="Vorgang") | Q(reference__icontains="Vorgang"),
                organization=self.context.organization,
            )

    def test_reviewer_shortcut_keeps_encoded_search_context(self):
        row = template_row("Brücke & Rathaus", "review")
        response = self.render_page({"q": "Brücke & Rathaus"}, [row])
        self.assertContains(response, 'href="/vorlagen/?state=review&amp;q=Br%C3%BCcke+%26+Rathaus#template-results"')
        self.assertContains(response, "Vorlagen in Prüfung")



    def test_quick_filters_keep_query_and_mark_one_current_link(self):
        visible = template_row("Brücke & Rathaus", "returned")
        hidden = template_row("Interner Entwurf", "returned")
        response = self.render_page({"q": "Brücke & Rathaus", "state": "returned"}, [visible, hidden], [visible])
        nav = response.content.decode().split('aria-label="Schnellfilter nach Bearbeitungsstand"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('href="/vorlagen/?q=Br%C3%BCcke+%26+Rathaus#template-results"', nav)
        self.assertIn('href="/vorlagen/?state=returned&amp;q=Br%C3%BCcke+%26+Rathaus#template-results" aria-current="page"', nav)
        self.assertEqual(nav.count('aria-current="page"'), 1)
        self.assertIn('<strong>1</strong><span>Zurückgegeben</span>', nav)
        self.assertNotContains(response, hidden.subject)


@override_settings(SERVER_ROLE="internal")
class TemplateIdentifierSearchTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.author_context = Membership.objects.create(
            user=self.clerk, organization=self.org, role="author",
        )
        session = self.client.session
        session["context_id"] = str(self.author_context.pk)
        session.save()
        self.kind = TemplateKind.objects.create(organization=self.org, name="Testvorlage")
        self.visible = Template.objects.create(
            organization=self.org, kind=self.kind, author=self.clerk,
            subject="Sanierung Gehweg", number="2026/073", reference="Bau & 32/17", state="review",
        )
        self.unreadable = Template.objects.create(
            organization=self.org, kind=self.kind, author=self.member,
            subject="Vertraulicher Vorgang", number="2026/073-F", reference="Bau & 32/17-Intern",
            classification="restricted", state="review",
        )
        other = Organization.objects.create(name="Andere Gemeinde", kind="municipality")
        other_kind = TemplateKind.objects.create(organization=other, name="Fremde Testvorlage")
        self.outside = Template.objects.create(
            organization=other, kind=other_kind, author=self.clerk,
            subject="Anderer Arbeitskontext", number="2026/073", reference="Bau & 32/17", state="review",
        )

    def test_search_by_number_or_reference_keeps_organization_and_acl(self):
        for term in ("2026/073", "Bau & 32/17", "Gehweg"):
            with self.subTest(term=term):
                result = self.client.get("/vorlagen/", {"q": term, "state": "review"})
                self.assertEqual(list(result.context["objects"]), [self.visible])
                self.assertEqual(result.context["accessible_count"], 1)
                self.assertContains(result, "Aktenzeichen: Bau &amp; 32/17")
                self.assertNotContains(result, self.unreadable.subject)
                self.assertNotContains(result, self.outside.subject)

    def test_search_by_an_unreadable_identifier_does_not_count_or_render_it(self):
        result = self.client.get("/vorlagen/", {"q": "32/17-Intern"})
        self.assertEqual(result.context["objects"], [])
        self.assertEqual(result.context["accessible_count"], 0)
        self.assertNotContains(result, self.unreadable.subject)
