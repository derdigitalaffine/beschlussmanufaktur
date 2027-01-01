"""Real authenticated native template-link workspace, without new access semantics."""
from uuid import uuid4

from django.conf import settings
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    AccessGrant, AuditEvent, Consultation, Membership, Organization, RegistryRecord,
    Template, TemplateKind, TemplateLink, TemplateVersion, User,
)
from .templates_service import archive


class TemplateLinkPickerTests(TestCase):
    def setUp(self):
        self.org=Organization.objects.create(name="Fiktive Gemeinde",kind="municipality")
        self.foreign_org=Organization.objects.create(name="Andere fiktive Gemeinde",kind="municipality")
        self.author=User.objects.create_user(username="synthetic-link-author",email="link-author@example.invalid")
        self.clerk=User.objects.create_user(username="synthetic-link-clerk",email="link-clerk@example.invalid")
        self.readonly=User.objects.create_user(username="synthetic-link-reader",email="link-reader@example.invalid")
        self.a=Membership.objects.create(organization=self.org,user=self.author,role="author")
        self.c=Membership.objects.create(organization=self.org,user=self.clerk,role="clerk")
        self.r=Membership.objects.create(organization=self.org,user=self.readonly,role="reviewer")
        kind=TemplateKind.objects.create(organization=self.org,name="Fiktive Art")
        foreign_kind=TemplateKind.objects.create(organization=self.foreign_org,name="Andere fiktive Art")
        self.source=Template.objects.create(organization=self.org,kind=kind,author=self.author,
            subject="Fiktive Ausgangsvorlage",markdown="Originaltext",version=3)
        self.visible=Template.objects.create(organization=self.org,kind=kind,author=self.author,
            subject="Fiktiver Bezug",number="2027/41",reference="AZ-FIKTIV-001",markdown="Synthetischer Text")
        self.new=Template.objects.create(organization=self.org,kind=kind,author=self.author,
            subject="Fiktiver Bezug",number="2027/42",reference="AZ-FIKTIV-002",markdown="Synthetischer Text")
        self.hidden=Template.objects.create(organization=self.org,kind=kind,author=self.clerk,
            subject="Nicht lesbares fiktives Ziel",number="2027/99",reference="AZ-FIKTIV-003",markdown="Nicht sichtbar")
        self.cross=Template.objects.create(organization=self.foreign_org,kind=foreign_kind,author=self.clerk,
            subject="Fiktiver Körperschaftsbezug",number="X/1",reference="AZ-FIKTIV-004",
            markdown="Lesbarer fiktiver Text",classification="committee",state="ready")
        committee=RegistryRecord.objects.create(organization=self.org,kind="committee",name="Fiktives Gremium")
        Consultation.objects.create(template=self.cross,committee=committee)
        self.cross_grant=AccessGrant.objects.create(organization=self.org,membership=self.a,resource_kind="registry",
            resource_id=committee.pk,actions=["read"],reason="Fiktive Gremienleseberechtigung")
        AccessGrant.objects.create(organization=self.org,membership=self.r,resource_kind="template",
            resource_id=self.source.pk,actions=["read"],reason="Fiktive Leseberechtigung")
        TemplateLink.objects.create(source=self.source,target=self.visible,description="Schon lesbare Beziehung")
        TemplateLink.objects.create(source=self.source,target=self.hidden,description="Nicht sichtbare Beziehungsnotiz")
        archive(self.source,self.author,"Fiktiver Archivstand")
        self.url=reverse("template_link",args=[self.source.pk])
        self.detail=reverse("template_detail",args=[self.source.pk])

    def login(self,user,context):
        self.client=Client(enforce_csrf_checks=True)
        self.client.force_login(user)
        session=self.client.session
        session["context_id"]=str(context.pk)
        session.save()

    def snapshot(self):
        return (
            list(Template.objects.order_by("pk").values()),
            list(TemplateVersion.objects.order_by("pk").values()),
            list(TemplateLink.objects.order_by("pk").values()),
            list(AuditEvent.objects.order_by("pk").values()),
        )

    def post(self,target,version=3,picker=True,description="Fiktive Beziehung"):
        data={"target":str(target),"expected_version":str(version),"description":description,
              "csrfmiddlewaretoken":self.client.cookies[settings.CSRF_COOKIE_NAME].value}
        if picker:data["return_picker"]="1"
        return self.client.post(self.url,data)

    def test_select_search_and_existing_links_only_show_permitted_current_targets(self):
        self.login(self.author,self.a)
        before=self.snapshot()
        detail=self.client.get(self.detail)
        self.assertContains(detail,f'href="{self.url}"')
        self.assertContains(detail,"Vorlagen suchen und verknüpfen")
        page=self.client.get(self.url,{"q":"AZ-FIKTIV"})
        self.assertEqual(page.status_code,200)
        self.assertEqual({obj.pk for obj in page.context["candidates"]},{self.visible.pk,self.new.pk})
        self.assertEqual([link.target_id for link in page.context["links"]],[self.visible.pk])
        self.assertContains(page,"Schon lesbare Beziehung")
        self.assertContains(page,"2027/41 · Fiktiver Bezug")
        self.assertContains(page,"2027/42 · Fiktiver Bezug")
        self.assertContains(page,"AZ-FIKTIV-002")
        self.assertContains(page,f'value="{self.visible.pk}"')
        self.assertContains(page,f'value="{self.new.pk}"')
        self.assertContains(page,f'href="{self.detail}#verknuepfung"')
        self.assertContains(page,"Vorlagen-ID direkt eingeben")
        self.assertContains(page,'name="expected_version" value="3"',count=2)
        for hidden in (self.hidden,self.cross):
            self.assertNotContains(page,hidden.subject)
            self.assertNotContains(page,str(hidden.pk))
        self.assertNotContains(page,"Nicht sichtbare Beziehungsnotiz")
        self.assertNotContains(page,self.hidden.number)
        self.assertNotContains(page,self.hidden.reference)
        for query in ("2027/42","AZ-FIKTIV-002","Fiktiver Bezug"):
            result=self.client.get(self.url,{"q":query})
            self.assertContains(result,f'value="{self.new.pk}"')
        empty=self.client.get(self.url,{"q":"AZ-FIKTIV-003"})
        self.assertEqual(empty.context["candidates"],[])
        self.assertNotContains(empty,self.hidden.subject)
        self.assertNotContains(empty,str(self.hidden.pk))
        self.assertEqual(self.snapshot(),before)

    def test_valid_local_and_existing_cross_org_exact_id_keep_version_archive_and_link_contract(self):
        self.login(self.author,self.a)
        self.client.get(self.url)
        initial=self.snapshot()
        stale=self.post(self.new.pk,version=2)
        self.assertRedirects(stale,self.url,fetch_redirect_response=False)
        self.assertEqual(self.snapshot(),initial)
        failed=self.client.get(self.url)
        self.assertContains(failed,"Verknüpfung nicht gespeichert")
        self.assertContains(failed,"die Eingabe wurde nicht übernommen")
        for target in (self.hidden.pk,uuid4(),"keine-gueltige-uuid",self.source.pk):
            with self.subTest(target=target):
                response=self.post(target)
                self.assertEqual(response.status_code,403)
                self.assertNotContains(response,self.hidden.subject,status_code=403)
                self.assertNotContains(response,"Nicht sichtbare Beziehungsnotiz",status_code=403)
                self.assertNotContains(response,self.hidden.number,status_code=403)
                self.assertNotContains(response,self.hidden.reference,status_code=403)
                if target != self.source.pk:
                    self.assertNotContains(response,str(target),status_code=403)
                self.assertEqual(self.snapshot(),initial)

        successful=self.post(self.new.pk)
        self.assertRedirects(successful,self.url,fetch_redirect_response=False)
        self.source.refresh_from_db()
        self.assertEqual(self.source.version,4)
        self.assertEqual(self.source.markdown,"Originaltext")
        self.assertEqual(TemplateLink.objects.get(source=self.source,target=self.new).description,"Fiktive Beziehung")
        page=self.client.get(self.url)
        self.assertContains(page,"2027/42")
        self.assertContains(page,"Fiktive Beziehung")
        self.assertEqual({link.target_id for link in page.context["links"]},{self.visible.pk,self.new.pk})
        # The previous exact-ID POST remains valid for an already readable
        # cross-organization template, without offering it as a new search hit.
        old=self.post(self.cross.pk,version=4,picker=False,description="Fiktiver Cross-org-Bezugshinweis")
        self.assertRedirects(old,self.detail,fetch_redirect_response=False)
        self.source.refresh_from_db()
        self.assertEqual(self.source.version,5)
        self.assertEqual(self.source.markdown,"Originaltext")
        self.assertTrue(TemplateLink.objects.filter(source=self.source,target=self.cross).exists())
        page=self.client.get(self.url)
        self.assertContains(page,self.cross.subject)
        self.assertContains(page,"Fiktiver Cross-org-Bezugshinweis")
        self.assertContains(page,f'href="{reverse("template_detail",args=[self.cross.pk])}"')
        self.assertNotIn(self.cross.pk,{candidate.pk for candidate in page.context["candidates"]})
        self.assertNotContains(page,self.hidden.subject)
        self.assertEqual(list(TemplateVersion.objects.filter(template=self.source,version=3).values()),initial[1])
        self.assertEqual(list(TemplateVersion.objects.filter(template=self.source).order_by("version").values_list("version",flat=True)),[3,4,5])
        self.assertEqual(AuditEvent.objects.filter(action="template.version",object_id=str(self.source.pk)).count(),2)
        self.assertEqual(TemplateLink.objects.filter(source=self.source).count(),4)
        # Revoking the actual grant removes the whole linked target from the
        # displayed worklist without deleting the stored relationship.
        self.cross_grant.revoked_at=timezone.now()
        self.cross_grant.save(update_fields=["revoked_at"])
        before_revoked=self.snapshot()
        revoked=self.client.get(self.url)
        self.assertNotContains(revoked,self.cross.subject)
        self.assertNotContains(revoked,str(self.cross.pk))
        self.assertNotContains(revoked,self.cross.number)
        self.assertNotContains(revoked,"Fiktiver Cross-org-Bezugshinweis")
        self.assertTrue(TemplateLink.objects.filter(source=self.source,target=self.cross).exists())
        self.assertEqual(self.snapshot(),before_revoked)

    def test_readonly_and_edit_without_read_cannot_use_new_get_workspace(self):
        self.login(self.readonly,self.r)
        before=self.snapshot()
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.snapshot(),before)
        AccessGrant.objects.create(organization=self.org,membership=self.a,resource_kind="template",
            resource_id=self.hidden.pk,actions=["edit"],reason="Fiktive reine Bearbeitungsberechtigung")
        self.login(self.author,self.a)
        hidden_url=reverse("template_link",args=[self.hidden.pk])
        result=self.client.get(hidden_url)
        self.assertEqual(result.status_code,403)
        self.assertNotContains(result,self.hidden.subject,status_code=403)
        self.assertEqual(self.snapshot(),before)
