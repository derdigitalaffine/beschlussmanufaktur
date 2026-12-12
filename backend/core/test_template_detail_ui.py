from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse
from django.utils import timezone

from .models import ReviewStep, Template, TemplateKind
from .test_meetings import MeetingFixture


@override_settings(SERVER_ROLE="internal")
class TemplateDetailUITests(SimpleTestCase):
    def setUp(self):
        self.factory=RequestFactory()
        self.context=SimpleNamespace(
            organization=SimpleNamespace(name="Musterstadt"),
            role="author", get_role_display=lambda: "Sachbearbeitung",
        )

    def render_detail(self,state,**overrides):
        obj=SimpleNamespace(
            pk=uuid4(), subject="Vorlage zur Brückensanierung",
            kind="Beschlussvorlage", number="", state=state, version=3,
            get_classification_display=lambda: "Gremienkreis",
            ui_status={"review":"In Prüfung","returned":"Zurückgegeben","ready":"Bereitgestellt"}.get(state,"Entwurf"),
            ui_tone="attention" if state=="returned" else "info",
            reference="", unit=None, fields={},
        )
        request=self.factory.get("/vorlagen/"+str(obj.pk)+"/")
        request.user=SimpleNamespace(is_authenticated=True, username="person", first_name="Erika")
        request.resolver_match=resolve(request.path)
        request.session={}
        request._messages=[]
        values={
            "context":self.context,"obj":obj,"body":"Ein fachlicher Vorlagentext.",
            "steps":[],"can_publish":False,"can_edit":True,"can_delegate":False,
            "versions":[],"comments":[],"attachments":[],"presence":[],
            "eligible":[],"consultations":[],"committees":[],
        }
        values.update(overrides)
        with patch("core.shell.active_context",return_value=self.context):
            return render_to_string("template_detail.html",values,request=request)

    def test_review_state_shows_version_context_and_no_duplicate_submit(self):
        html=self.render_detail("review")
        for text in ("Vorlage zur Brückensanierung","In Prüfung","Fassung 3",
                     "Prüfstand ansehen","Prüfung und Bereitstellung",
                     "Ausgaben und Veröffentlichung","Zusammenarbeit und Aufgaben",
                     "Anlagen","Beratungsfolge","Versionen"):
            self.assertIn(text,html)
        self.assertIn('id="pruefung"',html)
        self.assertIn('aria-current="step"',html)
        self.assertNotIn("Diese Fassung zur Prüfung geben",html)

    def test_section_links_have_focus_targets_without_extra_tab_stops(self):
        for state in ("draft","review"):
            html=self.render_detail(state,can_edit=state=="draft")
            for target in ("inhalt-vorlage","pruefung","anlagen","beratungsfolge",
                           "zusammenarbeit","versionen","ausgaben"):
                with self.subTest(state=state,target=target):
                    self.assertIn(f'href="#{target}"',html)
                    self.assertEqual(html.count(f'id="{target}" tabindex="-1"'),1)

    def test_returned_state_explains_reason_and_retains_submit_path(self):
        html=self.render_detail("returned")
        self.assertIn("zurückgegeben",html)
        self.assertIn("Diese Fassung zur Prüfung geben",html)
        self.assertIn("Vorlage bearbeiten",html)


    def test_attachments_separate_download_status_and_restricted_controls(self):
        plan = SimpleNamespace(pk=uuid4(),name="Schulweg & Lageplan.pdf",size=2048,checked=True,public=False)
        note = SimpleNamespace(pk=uuid4(),name="Hinweis.pdf",size=1024,checked=False,public=True)
        edit = self.render_detail("draft",attachments=[plan,note])
        read = self.render_detail("draft",attachments=[plan,note],can_edit=False)
        for html in (edit,read):
            self.assertIn('aria-labelledby="template-attachments-title"',html)
            self.assertIn('role="list"',html)
            self.assertIn(reverse("attachment_download",args=[plan.pk]),html)
            self.assertIn("Herunterladen: Schulweg &amp; Lageplan.pdf",html)
            self.assertIn("Inhalt geprüft",html)
            self.assertIn("Inhalt ungeprüft",html)
            self.assertIn("Für Veröffentlichung vorgesehen",html)
            self.assertIn("Geschützt",html)
        self.assertIn(reverse("attachment_change",args=[plan.pk]),edit)
        self.assertIn('name="expected_version" value="3"',edit)
        self.assertIn('name="action" value="remove"',edit)
        self.assertNotIn(reverse("attachment_change",args=[plan.pk]),read)
        self.assertNotIn('name="action" value="remove"',read)
        self.assertIn("Keine Anlagen vorhanden.",self.render_detail("draft"))


@override_settings(SERVER_ROLE="internal")
class TemplateReviewGroupTests(MeetingFixture, TestCase):
    def test_only_first_open_group_has_actions_and_completed_steps_remain_readable(self):
        kind = TemplateKind.objects.create(organization=self.org, name="Testvorlage")
        obj = Template.objects.create(organization=self.org, kind=kind, author=self.chair,
                                      subject="Vorlage für den Prüfablauf", state="review")
        steps = obj.review_steps
        later = steps.create(version=obj.version, name="Zweite Prüfgruppe", role="clerk", group=2)
        first = steps.create(version=obj.version, name="Erste offene Prüfung", role="clerk", group=1)
        parallel = steps.create(version=obj.version, name="Parallel prüfen", role="clerk", group=1)
        steps.create(version=obj.version, name="Zurückgabe aus früherem Durchlauf", role="clerk",
                     group=1, state="returned", comment="Bitte den Sachverhalt ergänzen.",
                     decided_by=self.chair, decided_at=timezone.now())
        url = reverse("template_detail", args=[obj.pk])
        def action(step):
            return f'action="{reverse("template_review", args=[step.pk])}"'

        page = self.client.get(url)
        self.assertContains(page, "Wartet auf vorherige Prüfgruppe")
        self.assertContains(page, "Bitte den Sachverhalt ergänzen.")
        self.assertContains(page, action(first))
        self.assertContains(page, action(parallel))
        self.assertNotContains(page, action(later))
        self.assertLess(page.content.index(b"Erste offene"), page.content.index(b"Zweite Pr"))

        ReviewStep.objects.filter(pk__in=[first.pk, parallel.pk]).update(state="approved")
        page = self.client.get(url)
        self.assertContains(page, "Freigegeben")
        self.assertContains(page, action(later))
        self.assertNotContains(page, action(first))
        self.assertNotContains(page, "Wartet auf vorherige Prüfgruppe")
