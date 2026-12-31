"""Actual invalid meeting-form requests keep actionable error links and inputs."""
from collections import Counter
from html.parser import HTMLParser

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import AgendaItem, Meeting, MeetingAmendment
from .test_meetings import MeetingFixture


def normalized(text):
    return " ".join(str(text).split())


class ErrorSummary(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.summaries = 0
        self.links = []
        self.anchor = None
        self.anchor_text = []
        self.summary_text = []
        self.ids = Counter()
        self.error_lists = 0
        self.in_error_list = False
        self.list_items = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if attributes.get("id"):
            self.ids[attributes["id"]] += 1
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif attributes.get("role") == "alert" and "task-errors" in attributes.get("class", "").split():
                self.depth = 1
                self.summaries += 1
        if not self.depth:
            return
        if tag == "ul" and "task-error-links" in attributes.get("class", "").split():
            self.error_lists += 1
            self.in_error_list = True
        if tag == "li" and self.in_error_list:
            self.list_items += 1
        if tag == "a":
            self.anchor = attributes.get("href")
            self.anchor_text = []

    def handle_data(self, data):
        if self.depth:
            self.summary_text.append(data)
        if self.anchor is not None:
            self.anchor_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor is not None:
            self.links.append((self.anchor, normalized("".join(self.anchor_text))))
            self.anchor = None
        if tag == "ul" and self.in_error_list:
            self.in_error_list = False
        if tag == "div" and self.depth:
            self.depth -= 1


@override_settings(SERVER_ROLE="internal")
class MeetingTaskErrorSummaryTests(MeetingFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.clerk)
        session = self.client.session
        session["context_id"] = str(self.c.pk)
        session.save()

    def parse(self, response):
        self.assertEqual(response.status_code, 200)
        parsed = ErrorSummary()
        parsed.feed(response.content.decode(response.charset))
        return parsed

    def invalid_post(self, url, data):
        initial = self.client.get(url)
        self.assertEqual(self.parse(initial).summaries, 0)
        self.assertContains(initial, 'name="csrfmiddlewaretoken"')
        response = self.client.post(
            url, data,
            HTTP_X_CSRFTOKEN=self.client.cookies[settings.CSRF_COOKIE_NAME].value,
        )
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'name="expected_version"')
        return response

    def assert_summary(self, response):
        parsed = self.parse(response)
        form = response.context["form"]
        self.assertTrue(form.errors)
        self.assertEqual(parsed.summaries, 1)
        self.assertEqual(parsed.error_lists, 1)
        expected = [
            ("#" + field.id_for_label,
             normalized(str(field.label) + ": " + "; ".join(map(str, field.errors))))
            for field in form.visible_fields() if field.errors
        ]
        self.assertEqual(parsed.links, expected)
        self.assertEqual(parsed.list_items, len(expected))
        # Every anchor still points exactly to its original rendered control.
        for href, _ in expected:
            self.assertEqual(parsed.ids[href[1:]], 1)
        # Preserve inline field feedback and existing hidden/non-field errors,
        # without inventing failed-field links or new error semantics.
        for field in form.visible_fields():
            if field.errors:
                self.assertGreaterEqual(parsed.ids[field.auto_id + "_error"], 1)
        summary_text = normalized(" ".join(parsed.summary_text))
        for error in form.non_field_errors():
            self.assertIn(normalized(error), summary_text)
        for field in form.hidden_fields():
            for error in field.errors:
                self.assertIn(normalized(error), summary_text)
        return form

    def test_planning_errors_name_the_corrections_and_keep_inputs(self):
        count = Meeting.objects.count()
        response = self.invalid_post(reverse("meeting_new"), {
            "committee": str(self.committee.pk),
            "title": "",
            "starts_at": "keine Zeit",
            "ends_at": "keine Zeit",
            "location": "Eingegebener Beispielort",
            "chair": str(self.chair.pk),
            "scribe": str(self.clerk.pk),
            "statutory_count": 13,
            "invitation_days": 4,
            "expected_version": "ungültig",
        })
        form = self.assert_summary(response)
        for field in ("title", "starts_at", "ends_at", "expected_version"):
            self.assertTrue(form[field].errors)
        self.assertEqual(form["location"].value(), "Eingegebener Beispielort")
        self.assertEqual(Meeting.objects.count(), count)

    def test_agenda_errors_reuse_existing_inline_and_nonfield_feedback(self):
        before_version = self.meeting.version
        response = self.invalid_post(reverse("meeting_agenda_new", args=[self.meeting.pk]), {
            "position": 0,
            "title": "",
            "public": "on",
            "estimated_minutes": "keine Zahl",
            "markdown": "Fiktiver, nicht gespeicherter Unterlagentext",
            "expected_version": "ungültig",
        })
        form = self.assert_summary(response)
        for field in ("title", "estimated_minutes", "expected_version"):
            self.assertTrue(form[field].errors)
        self.assertTrue(form.non_field_errors())
        self.assertEqual(form["markdown"].value(), "Fiktiver, nicht gespeicherter Unterlagentext")
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.version, before_version)
        self.assertFalse(AgendaItem.objects.filter(meeting=self.meeting).exists())

    def test_amendment_errors_include_all_messages_for_one_field(self):
        self.meeting.state = "invited"
        self.meeting.save(update_fields=["state"])
        before_version = self.meeting.version
        response = self.invalid_post(reverse("meeting_amendment", args=[self.meeting.pk]), {
            "kind": "urgent",
            "reason": "",
            "title": "",
            "position": 0,
            "markdown": "Fiktive Nachtragsunterlage",
            "expected_version": "ungültig",
        })
        form = self.assert_summary(response)
        for field in ("reason", "title", "position", "expected_version"):
            self.assertTrue(form[field].errors)
        # Invalid minimum + the existing urgent-specific mandatory rule.
        self.assertGreaterEqual(len(form["position"].errors), 2)
        self.assertEqual(form["markdown"].value(), "Fiktive Nachtragsunterlage")
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.version, before_version)
        self.assertFalse(MeetingAmendment.objects.filter(meeting=self.meeting).exists())

    def test_hidden_version_error_does_not_invent_visible_field_links(self):
        self.meeting.state = "invited"
        self.meeting.save(update_fields=["state"])
        response = self.invalid_post(reverse("meeting_amendment", args=[self.meeting.pk]), {
            "kind": "urgent",
            "reason": "Fiktiver Entwurf, nicht übernehmen",
            "title": "Fiktiver Punkt",
            "position": 1,
            "public": "on",
            "expected_version": "ungültig",
        })
        form = self.assert_summary(response)
        self.assertEqual(set(form.errors), {"expected_version"})
        self.assertFalse(MeetingAmendment.objects.filter(meeting=self.meeting).exists())
