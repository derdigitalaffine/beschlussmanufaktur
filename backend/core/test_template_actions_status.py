from datetime import timedelta
import re
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    Membership, Organization, Publication, ReviewStep, Template, TemplateComment,
    TemplateKind, TemplateParticipant, User,
)
from .templates_service import archive, touch
from .workflow import decide, publish, submit


class TemplateActionsStatusTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Fiktive Gemeinde", kind="municipality")
        self.author = User.objects.create_user(username="status-author", email="author-status@example.invalid")
        self.reviewer = User.objects.create_user(username="status-reviewer", email="review-status@example.invalid")
        self.clerk = User.objects.create_user(username="status-clerk", email="clerk-status@example.invalid")
        self.a = Membership.objects.create(user=self.author, organization=self.org, role="author")
        self.r = Membership.objects.create(user=self.reviewer, organization=self.org, role="reviewer")
        self.c = Membership.objects.create(user=self.clerk, organization=self.org, role="clerk")
        self.kind = TemplateKind.objects.create(
            organization=self.org, name="Test-Vorlage",
            workflow=[{"name": "Prüfung", "role": "clerk", "group": 1}],
        )
        self.obj = Template.objects.create(
            organization=self.org, kind=self.kind, author=self.author, subject="Fiktiver Gegenstand",
            markdown="Interner Testtext", public_markdown="Fiktive öffentliche Fassung",
            classification="public_planned",
        )
        archive(self.obj, self.author, "Fiktiver Entwurf")
        self.client = Client(enforce_csrf_checks=True)
        self.route = reverse("template_detail", args=[self.obj.pk])

    def login(self, context):
        self.client.force_login(context.user)
        session = self.client.session
        session["context_id"] = str(context.pk)
        session.save()

    def detail(self):
        response = self.client.get(self.route)
        self.assertEqual(response.status_code, 200)
        return response

    def post(self, url, data):
        detail = self.detail()
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', detail.content.decode())
        self.assertIsNotNone(token)
        return self.client.post(url, {**data, "csrfmiddlewaretoken": token.group(1)})

    def test_allowed_review_controls_have_distinct_contextual_names(self):
        self.kind.workflow = [
            {"name": "Fachprüfung", "role": "reviewer", "group": 1},
            {"name": "Fachprüfung", "role": "reviewer", "group": 1},
            {"name": "Spätere Prüfung", "role": "reviewer", "group": 2},
        ]
        self.kind.save(update_fields=["workflow"])
        submit(self.a, self.obj.pk, 1)
        self.login(self.r)
        response = self.detail()
        for index, step in enumerate(response.context["steps"], 1):
            url = reverse("template_review", args=[step.pk])
            if step.group == 1:
                self.assertContains(response, f'action="{url}"')
                self.assertContains(response, f'aria-label="Prüfvermerk: Fachprüfung · Prüfgruppe 1 · Schritt {index}"')
                self.assertContains(response, f'aria-label="Geprüft freigeben: Fachprüfung · Prüfgruppe 1 · Schritt {index}"')
                self.assertContains(response, f'aria-label="Mit Begründung zurückgeben: Fachprüfung · Prüfgruppe 1 · Schritt {index}"')
            else:
                self.assertNotContains(response, f'action="{url}"')
        self.assertContains(response, "Wartet auf vorherige Prüfgruppe")
        self.assertNotContains(response, 'aria-label="Interner Freigabestand"')
        self.assertEqual(ReviewStep.objects.filter(state="pending").count(), 3)

    def test_completed_task_preserves_first_timestamp_and_actions_follow_read_context(self):
        TemplateParticipant.objects.create(template=self.obj, membership=self.r, actions=["read"])
        already = TemplateComment.objects.create(
            template=self.obj, author=self.author, version=1, text="Frühere Aufgabe",
            task_assignee=self.reviewer, completed_at=timezone.now() - timedelta(hours=2),
        )
        mine = TemplateComment.objects.create(
            template=self.obj, author=self.author, version=1, text="Eigene Aufgabe",
            task_assignee=self.reviewer,
        )
        other = TemplateComment.objects.create(
            template=self.obj, author=self.author, version=1, text="Andere Aufgabe",
            task_assignee=self.clerk,
        )
        def complete_url(note):
            return reverse("template_task_complete", args=[note.pk])
        self.login(self.r)
        response = self.detail()
        self.assertContains(response, "Erledigt am")
        self.assertContains(response, f'action="{complete_url(mine)}"', count=1)
        self.assertNotContains(response, f'action="{complete_url(already)}"')
        self.assertNotContains(response, f'action="{complete_url(other)}"')
        self.assertEqual(self.post(complete_url(mine), {}).status_code, 302)
        mine.refresh_from_db()
        first = mine.completed_at
        self.assertIsNotNone(first)
        self.assertNotContains(self.detail(), f'action="{complete_url(mine)}"')
        with patch("core.collaboration_views.timezone.now", return_value=first + timedelta(minutes=2)):
            self.assertEqual(self.post(complete_url(mine), {}).status_code, 302)
        mine.refresh_from_db()
        self.assertEqual(mine.completed_at, first)
        other.refresh_from_db()
        self.assertIsNone(other.completed_at)
        self.login(self.a)
        self.assertContains(self.detail(), f'action="{complete_url(other)}"')
        self.assertNotContains(self.detail(), f'action="{complete_url(already)}"')
        self.assertEqual(self.obj.comments.count(), 3)

    def test_internal_release_display_tracks_current_and_previous_versions(self):
        self.login(self.c)
        self.assertContains(self.detail(), "Es ist keine interne öffentliche Freigabe erfasst.")
        submit(self.a, self.obj.pk, 1)
        step = ReviewStep.objects.get(template=self.obj)
        decide(self.c, step.pk, 1, "approve", "Fiktiv geprüft")
        publish(self.c, self.obj.pk, 1)
        current = self.detail()
        self.assertContains(current, "Fassung 1 ist intern zur Veröffentlichung freigegeben.")
        self.assertContains(current, "keine Bestätigung der Bereitstellung im Bürgerportal")
        self.assertNotContains(current, "Arbeitsfassung 2")
        self.obj.refresh_from_db()
        self.obj.markdown = "Neuer fiktiver Entwurf"
        touch(self.obj, self.author, "Neue Fassung")
        older = self.detail()
        self.assertContains(older, "Fassung 1 ist intern zur Veröffentlichung freigegeben.")
        self.assertContains(older, "Die Arbeitsfassung 2 ist nicht diese Freigabefassung.")
        self.assertContains(older, 'name="action" value="publish"')
        self.assertContains(older, 'name="action" value="withdraw"')
        self.login(self.a)
        self.assertNotContains(self.detail(), 'aria-label="Interner Freigabestand"')
        self.login(self.c)
        publish(self.c, self.obj.pk, 2, withdraw=True)
        self.assertContains(self.detail(), "Es ist keine interne öffentliche Freigabe erfasst.")
        self.assertEqual(Publication.objects.filter(template=self.obj).count(), 1)
        self.assertIsNotNone(Publication.objects.get(template=self.obj).withdrawn_at)
