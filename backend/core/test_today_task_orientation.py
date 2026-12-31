from datetime import timedelta
from html.parser import HTMLParser

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import AgendaItem, Decision, Meeting, Vote
from .test_meetings import MeetingFixture


class LinkText(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.links = []
        self.current = None
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.current = [dict(attrs).get("href", ""), ""]

    def handle_data(self, data):
        if self.current is not None:
            self.current[1] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            self.links.append(self.current)
            self.current = None


@override_settings(SERVER_ROLE="internal")
class TodayTaskOrientationTests(MeetingFixture, TestCase):
    def create_meeting(self, title, starts_at, state):
        return Meeting.objects.create(
            organization=self.org, committee=self.committee, title=title,
            starts_at=starts_at, ends_at=starts_at + timedelta(hours=1),
            location="Fiktiver Testsaal", chair=self.chair, scribe=self.clerk,
            created_by=self.clerk, state=state,
        )

    def create_decision(self, meeting, status, due_on, responsible):
        item = AgendaItem.objects.create(meeting=meeting, title="Gleicher TOP", position=1,
                                         proposed_by=self.clerk)
        vote = Vote.objects.create(meeting=meeting, item=item, wording="Fiktiver Beschluss",
                                   mode="manual", state="confirmed", opened_version=meeting.version,
                                   result={"outcome": "accepted"})
        return Decision.objects.create(vote=vote, wording=vote.wording, result=vote.result,
                                       chair_confirmation="Fiktive Feststellung",
                                       confirmed_by=self.clerk, responsible=responsible,
                                       status=status, due_on=due_on)

    def test_dashboard_identifies_each_preview_task_and_shows_scope(self):
        today = timezone.localdate()
        start = timezone.now() - timedelta(days=10)
        one = self.create_meeting("Erster Fiktiver Ausschuss", start, "finished")
        two = self.create_meeting("Zweiter Fiktiver Ausschuss", start + timedelta(days=1), "finished")
        visible = [
            self.create_decision(one if i % 2 == 0 else two, status,
                                 today + timedelta(days=i-2), self.clerk)
            for i, status in enumerate(("open", "in_progress", "reported", "open", "open", "reported"))
        ]
        other = self.create_decision(two, "open", today, self.member)
        closed = self.create_decision(two, "closed", today, self.clerk)
        no_task = self.create_decision(two, "not_required", today, self.clerk)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["today_open_count"], 6)
        self.assertEqual([x.pk for x in response.context["today_decisions"]],
                         [x.pk for x in visible[:4]])
        self.assertContains(response, "4 von 6 offenen Aufgaben angezeigt.")
        self.assertContains(response, 'class="ui-tag today-task-status" data-tone="info">Erledigung gemeldet')
        self.assertContains(response, 'class="ui-tag today-task-status" data-tone="info">In Bearbeitung')
        self.assertContains(response, "Alle zugänglichen Beschlüsse ansehen")
        links = LinkText(response).links
        for obj in visible[:4]:
            href = reverse("decision", args=[obj.pk])
            labels = [text for url, text in links if url == href]
            self.assertEqual(len(labels), 1)
            self.assertIn("Gleicher TOP", labels[0])
            self.assertIn(obj.vote.meeting.title, labels[0])
            self.assertIn("Sachstand öffnen", labels[0])
        for obj in visible[4:] + [other, closed, no_task]:
            self.assertNotContains(response, reverse("decision", args=[obj.pk]))

    def test_meeting_status_and_empty_controls_preserve_one_link(self):
        now = timezone.now()
        self.meeting.title = "Fiktiver Termin"
        self.meeting.starts_at, self.meeting.ends_at = now - timedelta(hours=2), now - timedelta(hours=1)
        self.meeting.state = "live"
        self.meeting.save()
        for paused, label in ((False, "Laufende Sitzung"), (True, "Sitzung unterbrochen")):
            with self.subTest(paused=paused):
                self.meeting.paused = paused
                self.meeting.save(update_fields=["paused"])
                response = self.client.get(reverse("home"))
                self.assertContains(response, f'<h3 id="today-meeting-title">{label}</h3>', html=True)
                url = reverse("meeting_detail", args=[self.meeting.pk])
                matching = [text for href, text in LinkText(response).links if href == url]
                self.assertEqual(len(matching), 1)
                self.assertIn(self.meeting.title, matching[0])
                self.assertIn("Sitzung und Unterlagen öffnen", matching[0])
                self.assertContains(response, "Geplanter Beginn:")
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["state"])
        response = self.client.get(reverse("home"))
        self.assertContains(response, "Aktuell kein zukünftiger, für Sie zugänglicher Termin.")
        self.assertContains(response, "Alle Sitzungen ansehen")
        self.assertNotContains(response, "today-task-summary")
