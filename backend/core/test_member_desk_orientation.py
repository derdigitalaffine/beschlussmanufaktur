from datetime import UTC, datetime, timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Meeting, Notification, WorkspaceEntry
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class MemberDeskOrientationTests(MeetingFixture, TestCase):
    def test_search_and_both_reset_controls_target_the_same_results_heading(self):
        for query in ("", "Ratssitzung", "Keine passenden Ergebnisse"):
            with self.subTest(query=query):
                response = self.client.get("/mein-bereich/", {"q": query})
                self.assertContains(response, 'action="/mein-bereich/#my-resources"', count=1)
                self.assertContains(response, 'id="my-resources" tabindex="-1"', count=1)
                self.assertContains(response, 'href="/mein-bereich/#my-resources"',
                                    count=(2 if query.startswith("Keine") else 1 if query else 0))
                self.assertEqual(len(response.context["objects"]), 0 if query.startswith("Keine") else 1)
                if query == "Ratssitzung":
                    self.assertContains(response, 'name="q" type="hidden" value="Ratssitzung"')
                    self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_visible_compact_context_and_list_limits_match_actual_get(self):
        start = datetime(2026, 12, 20, 10, tzinfo=UTC)
        self.meeting.title = "Gleichnamige Beratung"
        self.meeting.starts_at = start
        self.meeting.ends_at = start + timedelta(hours=2)
        self.meeting.location = "Raum A"
        self.meeting.state = "invited"
        self.meeting.save()
        meetings = [self.meeting]
        for i in range(1, 9):
            meetings.append(Meeting.objects.create(
                organization=self.org, committee=self.committee,
                title="Gleichnamige Beratung" if i == 1 else f"Weitere Sitzung {i}",
                starts_at=start+timedelta(days=i), ends_at=start+timedelta(days=i, hours=2),
                location="Raum B" if i == 1 else "Rathaus", chair=self.chair,
                scribe=self.clerk, created_by=self.clerk, state="invited",
            ))
        # Both equal-name meetings remain recent; the ninth/oldest is excluded.
        for i, meeting in enumerate(meetings):
            WorkspaceEntry.objects.create(
                owner=self.clerk, context=self.c, kind="meeting", resource_id=meeting.pk,
                favorite=i < 2, viewed_at=start-timedelta(minutes=i),
            )
        Notification.objects.bulk_create([
            Notification(user=self.clerk, text=f"Ungelesener Hinweis {i}", path="/mein-bereich/")
            for i in range(21)
        ])
        Notification.objects.create(user=self.clerk, text="Gelesener Hinweis",
                                    path="/mein-bereich/", read_at=timezone.now())
        with timezone.override("Europe/Berlin"):
            response = self.client.get("/mein-bereich/")
            filtered = self.client.get("/mein-bereich/", {"q": "Gleichnamige Beratung"})
        self.assertEqual(len(response.context["recent"]), 8)
        self.assertEqual(len(response.context["favorites"]), 2)
        self.assertEqual(len(response.context["notifications"]), 20)
        self.assertContains(response, "Bis zu 8 Vorgänge")
        self.assertContains(response, "Bis zu 20 ungelesene Hinweise")
        self.assertContains(filtered, "Bis zu 8 Vorgänge in dieser Suche")
        self.assertEqual(len(filtered.context["recent"]), 2)
        self.assertEqual(len(filtered.context["objects"]), 2)
        html = response.content.decode()
        for heading in ("fav-heading", "recent-heading"):
            section = html.split(f'aria-labelledby="{heading}"', 1)[1].split("</section>", 1)[0]
            for i, room in ((0, "Raum A"), (1, "Raum B")):
                meeting = meetings[i]
                self.assertIn(f'href="/sitzungen/{meeting.pk}/"', section)
                self.assertIn(f'{20+i}.12.2026, 11:00 Uhr</time> · Rat · {room}', section)
            self.assertNotIn(f'href="/sitzungen/{meetings[-1].pk}/"', section)
        notices = html.split('aria-labelledby="member-notices"', 1)[1].split("</aside>", 1)[0]
        self.assertEqual(notices.count('class="member-notice"'), 20)
        self.assertNotIn("Gelesener Hinweis", notices)
