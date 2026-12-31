from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone

from .decision_views import index


USER_ID = uuid4()


def decision_row(title, state, due_on=None, responsible_id=None):
    return SimpleNamespace(
        pk=uuid4(),
        wording=title + ": Beschlussfassung",
        status=state, due_on=due_on, responsible_id=responsible_id,
        responsible=None, version=2,
        vote=SimpleNamespace(
            meeting=SimpleNamespace(title="Gemeinderat am Freitag"),
            item=SimpleNamespace(title=title),
        ),
    )


@override_settings(SERVER_ROLE="internal")
class DecisionWorklistUITests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.context = SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"),
            role="clerk", get_role_display=lambda: "Sitzungsdienst",
        )

    def render_page(self, params, decisions, allowed=None):
        request = self.factory.get("/beschluesse/", params)
        request.user = SimpleNamespace(is_authenticated=True, username="clerk", pk=USER_ID)
        request.resolver_match = resolve("/beschluesse/")
        request.session = {}
        request._messages = []
        with (
            patch("core.decision_views.active_context", return_value=self.context),
            patch("core.shell.active_context", return_value=self.context),
            patch("core.decision_views.access", side_effect=lambda ctx, item: allowed is None or item in allowed),
            patch("core.decision_views.Decision.objects.select_related") as queryset,
        ):
            queryset.return_value.filter.return_value = decisions
            return index(request)

    def test_overdue_focus_excludes_nonpermitted_decisions_from_counts(self):
        past = timezone.localdate() - timedelta(days=4)
        visible = decision_row("Brücke sanieren", "in_progress", past, USER_ID)
        normal = decision_row("Parkpflege", "closed", past, USER_ID)
        denied = decision_row("Vertraulicher Beschluss", "open", past, USER_ID)
        response = self.render_page({"focus": "overdue"}, [visible, normal, denied], [visible, normal])
        html = response.content.decode("utf-8")
        self.assertContains(response, "Brücke sanieren")
        self.assertContains(response, "Frist überschritten")
        self.assertNotIn("Parkpflege", html)
        self.assertNotIn("Vertraulicher Beschluss", html)
        self.assertIn("1</strong><span>Überfällige Beschlüsse", html)
        self.assertIn("2</strong><span>Mir zugewiesen", html)

    def test_mine_filter_returns_only_assigned_decisions(self):
        mine = decision_row("Wegesanierung", "open", responsible_id=USER_ID)
        other = decision_row("Haushaltsplanung", "open", responsible_id=uuid4())
        response = self.render_page({"focus": "mine"}, [other, mine])
        self.assertContains(response, "Wegesanierung")
        self.assertNotContains(response, "Haushaltsplanung")
        self.assertContains(response, "Mir zugewiesen")

    def test_decision_has_one_named_navigation_target_and_keeps_status_labels(self):
        past = timezone.localdate() - timedelta(days=4)
        first = decision_row("Brücke & Tunnel", "in_progress", past, USER_ID)
        second = decision_row("Altes Rathaus", "closed")
        response = self.render_page({}, [first, second])
        for item in (first, second):
            self.assertContains(response, f'href="{reverse("decision", args=[item.pk])}"', count=1)
        self.assertContains(response, "Brücke &amp; Tunnel")
        self.assertContains(response, "Altes Rathaus")
        self.assertContains(response, "Sachstand öffnen", count=2)
        self.assertContains(response, 'data-tone="danger">Frist überschritten</span>', count=1)

    def test_unknown_state_and_focus_default_to_all(self):
        available = decision_row("Kita-Instandsetzung", "reported")
        response = self.render_page({"state": "other", "focus": "other"}, [available])
        self.assertContains(response, "Kita-Instandsetzung")
        self.assertNotContains(response, "Filter aktiv")

    def test_no_context_denies_without_data_query(self):
        request = self.factory.get("/beschluesse/")
        request.user = SimpleNamespace(is_authenticated=True)
        with patch("core.decision_views.active_context", return_value=None):
            with self.assertRaises(PermissionDenied):
                index(request)

    def test_dashboard_shortcuts_preserve_search_and_state_with_encoded_urls(self):
        item=decision_row("Brücke & Tunnel", "in_progress",timezone.localdate()-timedelta(days=1),USER_ID)
        response=self.render_page({"q":"Brücke & Tunnel","state":"in_progress"},[item])
        self.assertContains(response,'href="/beschluesse/?focus=overdue&amp;q=Br%C3%BCcke+%26+Tunnel&amp;state=in_progress#decisions-title"')
        self.assertContains(response,'href="/beschluesse/?focus=mine&amp;q=Br%C3%BCcke+%26+Tunnel&amp;state=in_progress#decisions-title"')
        self.assertContains(response,"Brücke &amp; Tunnel")

    def test_shortcut_discards_invalid_state_and_focus(self):
        item=decision_row("Rathaus", "open")
        response=self.render_page({"state":"unexpected","focus":"bad"},[item])
        self.assertContains(response,'href="/beschluesse/?focus=overdue#decisions-title"')
        self.assertNotContains(response,"state=unexpected")

    def test_active_shortcut_has_accessible_current_state(self):
        item = decision_row("Wegesanierung", "open", responsible_id=USER_ID)
        response = self.render_page({"focus": "mine"}, [item])
        html = response.content.decode("utf-8")
        self.assertIn('href="/beschluesse/?focus=mine#decisions-title" aria-current="true"', html)
        self.assertNotIn('href="/beschluesse/?focus=overdue#decisions-title" aria-current="true"', html)
        self.assertIn('role="status" aria-live="polite"', html)

    def test_shortcut_counts_match_retained_query_and_state_not_current_focus(self):
        past = timezone.localdate() - timedelta(days=4)
        match_mine = decision_row("Brücke Nord", "in_progress", past, USER_ID)
        match_other = decision_row("Brücke Süd", "in_progress", past, uuid4())
        wrong_state = decision_row("Brücke West", "open", past, USER_ID)
        wrong_query = decision_row("Rathaus", "in_progress", past, USER_ID)
        denied = decision_row("Brücke intern", "in_progress", past, USER_ID)
        rows = [match_mine, match_other, wrong_state, wrong_query, denied]
        allowed = rows[:-1]
        params = {"q": "Brücke", "state": "in_progress"}
        mine = self.render_page({**params, "focus": "mine"}, rows, allowed)
        overdue = self.render_page({**params, "focus": "overdue"}, rows, allowed)

        for result in (mine, overdue):
            self.assertContains(result, "4</strong><span>Zugängliche Beschlüsse")
            self.assertContains(result, "2</strong><span>Überfällige Beschlüsse")
            self.assertContains(result, "1</strong><span>Mir zugewiesen")
            self.assertContains(result, 'aria-describedby="decision-shortcut-scope"', count=2)
            self.assertNotContains(result, "Brücke intern")
        self.assertContains(mine, "Brücke Nord")
        self.assertNotContains(mine, "Brücke Süd")
        self.assertContains(overdue, "Brücke Süd")


    def test_pagination_keeps_authorized_filters_counts_and_order(self):
        today = timezone.localdate()
        valid = [
            decision_row(f"Brücke & Tunnel {i:02}", "in_progress", today + timedelta(days=i - 4), USER_ID)
            for i in range(27)
        ]
        denied = decision_row("Brücke & Tunnel intern", "in_progress", today - timedelta(days=8), USER_ID)
        other_state = decision_row("Brücke & Tunnel abgeschlossen", "closed", today, USER_ID)
        wrong_owner = decision_row("Brücke & Tunnel anderes Konto", "in_progress", today, uuid4())
        rows = [*reversed(valid), denied, other_state, wrong_owner]
        allowed = [*valid, other_state, wrong_owner]
        filters = {"q": "Brücke & Tunnel", "state": "in_progress", "focus": "mine"}
        first = self.render_page(filters, rows, allowed)
        second = self.render_page({**filters, "page": "2"}, rows, allowed)

        self.assertContains(first, "Beschlüsse 1–25 von 27 · Filter aktiv")
        self.assertContains(second, "Beschlüsse 26–27 von 27 · Filter aktiv")
        self.assertContains(first, "Seite 1 von 2")
        self.assertContains(second, "Seite 2 von 2")
        prefix = "/beschluesse/?q=Br%C3%BCcke+%26+Tunnel&amp;state=in_progress"
        self.assertContains(first, f'href="{prefix}&amp;page=2&amp;focus=mine#decisions-title" rel="next"')
        self.assertContains(second, f'href="{prefix}&amp;page=1&amp;focus=mine#decisions-title" rel="prev"')
        self.assertContains(second, 'href="/beschluesse/?focus=overdue&amp;q=Br%C3%BCcke+%26+Tunnel&amp;state=in_progress#decisions-title"')
        self.assertNotContains(second, 'rel="next"')
        self.assertContains(first, "Brücke &amp; Tunnel 24")
        self.assertNotContains(first, "Brücke &amp; Tunnel 25")
        self.assertNotContains(second, "Brücke &amp; Tunnel 24")
        self.assertContains(second, "Brücke &amp; Tunnel 25")
        for response in (first, second):
            self.assertContains(response, "29</strong><span>Zugängliche Beschlüsse")
            self.assertContains(response, "27</strong><span>Mir zugewiesen")
            self.assertNotContains(response, "Brücke &amp; Tunnel intern")

        invalid = self.render_page({**filters, "page": "unbekannt"}, rows, allowed)
        self.assertContains(invalid, "Seite 1 von 2")

    def test_return_context_is_bounded_and_only_added_to_filtered_or_paginated_detail_links(self):
        from django.http import QueryDict
        from .decision_views import _detail_list_params
        mine = decision_row("Brücke & Tunnel", "in_progress", responsible_id=USER_ID)
        response = self.render_page({"q": "Brücke & Tunnel", "state": "in_progress", "focus": "mine"}, [mine])
        detail = reverse("decision", args=[mine.pk])
        self.assertContains(response, f'href="{detail}?from_list=1&amp;q=Br%C3%BCcke+%26+Tunnel&amp;state=in_progress&amp;focus=mine"')
        self.assertContains(response, 'id="decisions-title" tabindex="-1"')
        inputs = QueryDict("from_list=1&q=Rathaus&state=closed&focus=invalid&page=12&next=https%3A%2F%2Fexample.test")
        self.assertEqual(_detail_list_params(inputs), {"q": "Rathaus", "state": "closed", "page": 12})
        self.assertEqual(_detail_list_params(QueryDict("q=Rathaus&page=12")), {})
        self.assertEqual(_detail_list_params(QueryDict("from_list=1&page=90000000")), {})
