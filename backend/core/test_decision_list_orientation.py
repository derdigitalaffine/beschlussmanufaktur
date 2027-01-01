from datetime import UTC, datetime, timedelta
from html import escape
from urllib.parse import parse_qs, urlsplit

from django.test import TestCase, override_settings
from django.utils import timezone

from .models import AgendaItem, Decision, Meeting, Vote
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class DecisionListOrientationTests(MeetingFixture, TestCase):
    def make_decision(self, meeting, title, wording, position, state="open"):
        item = AgendaItem.objects.create(meeting=meeting, title=title,
                                         position=position, proposed_by=self.clerk)
        vote = Vote.objects.create(meeting=meeting, item=item, wording=wording,
                                   mode="manual", state="confirmed",
                                   opened_version=meeting.version, result={"outcome": "accepted"})
        return Decision.objects.create(vote=vote, wording=wording, result=vote.result,
                                       chair_confirmation="Synthetische Feststellung",
                                       confirmed_by=self.clerk, responsible=self.clerk,
                                       due_on=timezone.localdate()-timedelta(days=1), status=state)

    def test_equal_titles_include_existing_session_identity_and_date_in_link_name(self):
        start = datetime(2026, 12, 1, 10, tzinfo=UTC)
        self.meeting.title = "Reguläre Beratung"
        self.meeting.starts_at = start
        self.meeting.ends_at = start + timedelta(hours=2)
        self.meeting.state = "invited"
        self.meeting.save()
        second = Meeting.objects.create(
            organization=self.org, committee=self.committee, title=self.meeting.title,
            starts_at=start+timedelta(days=1), ends_at=start+timedelta(days=1, hours=2),
            location="Rathaus", chair=self.chair, scribe=self.clerk,
            created_by=self.clerk, state="invited",
        )
        decisions = [self.make_decision(m, "Bericht", "Straße & Bau", 1)
                     for m in (self.meeting, second)]
        with timezone.override("Europe/Berlin"):
            response = self.client.get("/beschluesse/", {"q": "Straße & Bau"})
        self.assertEqual(len(response.context["objects"]), 2)
        html = response.content.decode()
        for i, decision in enumerate(decisions, 1):
            pk = decision.pk
            label_ids = f"decision-item-{pk} decision-action-{pk} decision-meeting-{pk}"
            self.assertContains(response, f'aria-labelledby="{label_ids}"', count=1)
            for label_id in label_ids.split():
                self.assertContains(response, f'id="{label_id}"', count=1)
            self.assertContains(response, f'id="decision-item-{pk}">Bericht</span>', count=1)
            self.assertIn(f'id="decision-meeting-{pk}">Reguläre Beratung · '
                          f'<time datetime="2026-12-0{i}T11:00:00+01:00">0{i}.12.2026</time>', html)
            self.assertContains(response, f'href="/beschluesse/{pk}/?from_list=1&amp;q=Stra%C3%9Fe+%26+Bau"',
                                count=1)

    def test_actual_filtered_pages_and_reset_targets_keep_canonical_query(self):
        self.meeting.state = "invited"
        self.meeting.save(update_fields=["state"])
        query = "Straße & Bau #1"
        for i in range(27):
            self.make_decision(self.meeting, f"Synthetischer TOP {i}", query, i+1)
        self.make_decision(self.meeting, "Anderer TOP", "Nicht passender Sachstand", 28)
        page1 = self.client.get("/beschluesse/", {"q": query, "state": "open", "focus": "mine"})
        self.assertEqual(page1.context["page"].paginator.count, 27)
        self.assertEqual(len(page1.context["objects"]), 25)
        self.assertContains(page1, 'action="/beschluesse/#decisions-title"', count=1)
        self.assertContains(page1, 'href="/beschluesse/#decisions-title"', count=1)
        self.assertContains(page1, 'aria-describedby="decision-state-scope"', count=1)
        self.assertContains(page1, "unabhängig von Suche und Frist-/Zuständigkeitsfokus", count=1)
        self.assertEqual(next(f["count"] for f in page1.context["state_filters"] if f["value"]=="open"), 28)
        for key in ("overdue_focus_url", "mine_focus_url", "next_page_url"):
            self.assertContains(page1, f'href="{escape(page1.context[key])}#decisions-title"', count=1)
            self.assertEqual(parse_qs(urlsplit(page1.context[key]).query)["q"], [query])
        page2 = self.client.get(page1.context["next_page_url"])
        self.assertEqual(len(page2.context["objects"]), 2)
        self.assertContains(page2, f'href="{escape(page2.context["previous_page_url"])}#decisions-title"',
                            count=1)
        self.assertContains(page2, 'id="decisions-title" tabindex="-1"', count=1)
        self.assertEqual(parse_qs(urlsplit(page2.context["previous_page_url"]).query),
                         {"q":[query], "state":["open"], "page":["1"], "focus":["mine"]})
        empty = self.client.get("/beschluesse/", {"q": "Unbekannter Suchbegriff"})
        self.assertContains(empty, 'href="/beschluesse/#decisions-title"', count=2)
        self.assertContains(empty, "Keine passenden Beschlüsse", count=1)
