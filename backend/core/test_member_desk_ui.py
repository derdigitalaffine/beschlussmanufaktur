from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve
from django.utils import timezone

from .member_views import desk
from .test_meetings import MeetingFixture


def meeting_row():
    pk=uuid4()
    return {
        "id":pk,"kind":"meeting","title":"Ratssitzung im Dezember",
        "subtitle":"Musterstadt · Gemeinderat",
        "url":f"/sitzungen/{pk}/","starts_at":timezone.now()+timedelta(days=7),
        "location":"Ratssaal","version":3,"status_label":"Eingeladen","focus_priority":1,
    }


@override_settings(SERVER_ROLE="internal")
class MemberDeskUITests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory()
        self.context=SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"),
            role="member", user_id=uuid4(), get_role_display=lambda:"Ratsmitglied",
        )

    def request(self,method="get",data=None):
        request=(self.factory.post("/mein-bereich/",data) if method=="post"
                 else self.factory.get("/mein-bereich/",data))
        request.user=SimpleNamespace(is_authenticated=True, pk=self.context.user_id,username="test")
        request.resolver_match=resolve("/mein-bereich/")
        request.session={}
        request._messages=[]
        return request

    def test_next_meeting_and_offline_limits_are_visible(self):
        item=meeting_row()
        with (
            patch("core.member_views.active_context",return_value=self.context),
            patch("core.shell.active_context",return_value=self.context),
            patch("core.member_views.resources",return_value=[item]),
            patch("core.member_views.WorkspaceEntry.objects.filter",return_value=[]),
            patch("core.member_views.Notification.objects.filter") as notifications,
        ):
            notifications.return_value.order_by.return_value.__getitem__.return_value=[]
            response=desk(self.request())
        self.assertContains(response,"Ratssitzung im Dezember")
        self.assertContains(response,"Eingeladen")
        self.assertContains(response,"Persönliche Notiz")
        self.assertContains(response,"nicht automatisch offline verfügbar")
        self.assertContains(response,"Abstimmungen bleiben ausschließlich online")
        self.assertContains(response,'name="resource_id"')
        self.assertContains(response,'name="favorite" type="hidden" value="1"')
        self.assertContains(response,'Als Favorit merken<span class="visually-hidden">: Ratssitzung im Dezember</span>')

    def test_each_card_and_result_has_one_open_action_without_losing_secondary_actions(self):
        meeting = meeting_row()
        template = {
            "id": uuid4(), "kind": "template", "title": "Haushaltsvorlage",
            "url": "/vorlagen/haushalt/", "subtitle": "Vorlage 3/26",
        }
        with (
            patch("core.member_views.active_context", return_value=self.context),
            patch("core.shell.active_context", return_value=self.context),
            patch("core.member_views.resources", return_value=[meeting, template]),
            patch("core.member_views.WorkspaceEntry.objects.filter", return_value=[]),
            patch("core.member_views.Notification.objects.filter") as notifications,
        ):
            notifications.return_value.order_by.return_value.__getitem__.return_value = []
            response = desk(self.request())
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        focus = html.split('aria-labelledby="member-next-heading"', 1)[1].split("</section>", 1)[0]
        results = html.split('aria-labelledby="my-resources"', 1)[1].split("</section>", 1)[0]
        for area, resource in ((focus, meeting), (results, meeting), (results, template)):
            with self.subTest(target=resource["url"], focus=area == focus):
                self.assertEqual(area.count(f'href="{resource["url"]}"'), 1)
        self.assertIn("Sitzung öffnen", focus)
        self.assertIn("Sitzung öffnen", results)
        self.assertIn("Unterlage öffnen", results)
        self.assertIn("Persönliche Notiz", focus)
        self.assertIn("Meine Notiz", results)
        for area in (focus, results):
            self.assertIn(f'href="/static/offline.html?meeting={meeting["id"]}"', area)
        self.assertEqual(results.count('name="csrfmiddlewaretoken"'), 2)
        self.assertEqual(results.count('name="resource_id"'), 2)

    def test_forged_favorite_not_in_allowed_resources_is_rejected(self):
        allowed=meeting_row()
        unknown_id=uuid4()
        with (
            patch("core.member_views.active_context",return_value=self.context),
            patch("core.member_views.resources",return_value=[allowed]),
        ):
            with self.assertRaises(PermissionDenied):
                desk(self.request("post",{"kind":"meeting","resource_id":str(unknown_id)}))

    def test_empty_results_do_not_claim_offline_sync(self):
        with (
            patch("core.member_views.active_context",return_value=self.context),
            patch("core.shell.active_context",return_value=self.context),
            patch("core.member_views.resources",return_value=[]),
            patch("core.member_views.WorkspaceEntry.objects.filter",return_value=[]),
            patch("core.member_views.Notification.objects.filter") as notifications,
        ):
            notifications.return_value.order_by.return_value.__getitem__.return_value=[]
            response=desk(self.request())
        self.assertContains(response,"Keine freigegebenen Treffer")
        self.assertContains(response,"Keine zukünftige Sitzung")

    def test_favorite_action_returns_to_filtered_results_without_open_redirect(self):
        item=meeting_row()
        with (
            patch("core.member_views.active_context",return_value=self.context),
            patch("core.member_views.resources",return_value=[item]) as permitted,
            patch("core.member_views.WorkspaceEntry.objects.update_or_create") as save,
        ):
            response=desk(self.request("post",{
                "kind":"meeting","resource_id":str(item["id"]),"favorite":"1",
                "q":"Rat & Bau","next":"https://example.org/redirect",
            }))
        permitted.assert_called_once_with(self.context)
        self.assertEqual(save.call_args.kwargs["defaults"], {"favorite": True})
        self.assertEqual(response.status_code,302)
        self.assertEqual(response["Location"],"/mein-bereich/?q=Rat+%26+Bau")
        self.assertNotIn("example.org",response["Location"])

    def test_favorite_search_context_is_escaped_in_post_form(self):
        item=meeting_row()
        with (
            patch("core.member_views.active_context",return_value=self.context),
            patch("core.shell.active_context",return_value=self.context),
            patch("core.member_views.resources",return_value=[item]),
            patch("core.member_views.WorkspaceEntry.objects.filter",return_value=[]),
            patch("core.member_views.Notification.objects.filter") as notifications,
        ):
            notifications.return_value.order_by.return_value.__getitem__.return_value=[]
            response=desk(self.request(data={"q":'Rat " & Bau'}))
        self.assertContains(response,'name="q" type="hidden" value="Rat &quot; &amp; Bau"')

    def test_mandate_desk_limits_template_query_to_active_organization(self):
        from .member_views import resources
        context=self.context
        context.pk=uuid4()
        context.user=SimpleNamespace(pk=context.user_id)
        with (
            patch("core.member_views.available_contexts") as available,
            patch("core.member_views.Meeting.objects.select_related") as meetings,
            patch("core.member_views.Template.objects.select_related") as templates,
        ):
            available.return_value.filter.return_value.exists.return_value=True
            meetings.return_value.filter.return_value.annotate.return_value=[]
            templates.return_value.filter.return_value=[]
            self.assertEqual(resources(context,"Sitzung"),[])
            templates.return_value.filter.assert_called_once_with(organization=context.organization)

    def test_mandate_desk_handles_missing_meeting_venue(self):
        from .member_views import resources
        context=self.context
        context.pk=uuid4()
        context.user=SimpleNamespace(pk=context.user_id)
        obj=SimpleNamespace(
            pk=uuid4(), title="Ratssitzung",committee=SimpleNamespace(name="Gemeinderat"),
            location=None,starts_at=timezone.now()+timedelta(days=2),version=1,state="invited",focus_priority=1,
        )
        with (
            patch("core.member_views.available_contexts") as available,
            patch("core.member_views.Meeting.objects.select_related") as meetings,
            patch("core.member_views.meeting_access",return_value=True),
            patch("core.member_views.Template.objects.select_related") as templates,
        ):
            available.return_value.filter.return_value.exists.return_value=True
            meetings.return_value.filter.return_value.annotate.return_value=[obj]
            templates.return_value.filter.return_value=[]
            rows=resources(context,"Ratssitzung")
            self.assertEqual(len(rows),1)
            self.assertIsNone(rows[0]["location"])


@override_settings(SERVER_ROLE="internal")
class MemberDeskMeetingPriorityTests(MeetingFixture, TestCase):
    def test_search_result_displays_the_meeting_start_in_local_time(self):
        for month, local_time, offset in ((1, "19:00", "+01:00"), (7, "20:00", "+02:00")):
            with self.subTest(month=month):
                self.meeting.starts_at = datetime(2026, month, 20, 18, tzinfo=UTC)
                self.meeting.ends_at = self.meeting.starts_at + timedelta(hours=2)
                self.meeting.state = "finished"
                self.meeting.save(update_fields=["starts_at", "ends_at", "state"])
                with timezone.override("Europe/Berlin"):
                    response = self.client.get("/mein-bereich/", {"q": "Ratssitzung"})
                item = response.content.decode().split('aria-labelledby="my-resources"', 1)[1]
                self.assertIn(f'<time datetime="2026-{month:02d}-20T{local_time}:00{offset}">20.{month:02d}.2026, {local_time} Uhr</time>', item)
                self.assertIn("· Rat", item)
                self.assertIn("· Rathaus", item)
                self.assertNotIn("18:00:00+00:00", item)

    def test_running_meeting_remains_the_focus_without_ignoring_the_search(self):
        from .models import Meeting

        now = timezone.now()
        future = Meeting.objects.create(
            organization=self.org, committee=self.committee, title="Künftige Beratung",
            starts_at=now + timedelta(days=1), ends_at=now + timedelta(days=1, hours=2),
            location="Rathaus", chair=self.chair, scribe=self.clerk,
            created_by=self.clerk, state="invited",
        )
        self.meeting.starts_at, self.meeting.ends_at = now - timedelta(hours=2), now - timedelta(minutes=5)
        self.meeting.state, self.meeting.paused = "live", True
        self.meeting.save()

        response = self.client.get("/mein-bereich/")
        self.assertEqual(response.context["next_meeting"]["id"], self.meeting.id)
        self.assertContains(response, "Laufende Sitzung")
        self.assertContains(response, "Sitzung unterbrochen")
        self.assertContains(response, "Geplanter Beginn:")
        response = self.client.get("/mein-bereich/", {"q": "Künftige Beratung"})
        self.assertEqual(response.context["next_meeting"]["id"], future.id)
        self.assertNotContains(response, self.meeting.title)
        self.meeting.state = "finished"
        self.meeting.save(update_fields=["state"])
        self.assertEqual(self.client.get("/mein-bereich/").context["next_meeting"]["id"], future.id)
