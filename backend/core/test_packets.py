import io,tempfile
from django.test import TestCase,override_settings
from django.core.files.base import ContentFile
from django.core.exceptions import PermissionDenied
from django.core.management import call_command
from django.core import mail
from django.utils import timezone
from pypdf import PdfReader
from .test_meetings import MeetingFixture
from .models import TemplateKind,Template,Attachment,InvitationDelivery
from .templates_service import archive
from .meetings_service import save_item,issue,meeting_snapshot
from .invitation_packets import packet,calendar

class PacketTests(MeetingFixture,TestCase):
    def test_combined_pdf_includes_approved_attachment(self):
        with tempfile.TemporaryDirectory() as root,override_settings(MEDIA_ROOT=root):
            kind=TemplateKind.objects.create(organization=self.org,name='Beschluss')
            obj=Template.objects.create(organization=self.org,kind=kind,author=self.clerk,subject='Bau',markdown='Vorlagentext',state='ready')
            a=Attachment(template=obj,name='Anlage.txt',size=10,media_type='text/plain',checked=True,digest=__import__('hashlib').sha256(b'ANLAGENINHALT').hexdigest());a.file.save('private.bin',ContentFile(b'ANLAGENINHALT'));archive(obj,self.clerk,'Bereitgestellt')
            save_item(self.c,self.meeting.pk,1,{'title':'Bau','position':1,'public':True,'template':obj});self.meeting.refresh_from_db()
            invitation=issue(self.c,self.meeting.pk,self.meeting.version)
            result=packet(invitation.snapshot,self.c);reader=PdfReader(io.BytesIO(result));text=''.join(p.extract_text() for p in reader.pages)
            self.assertIn('ANLAGENINHALT',text);self.assertIn('Seite',text);self.assertGreaterEqual(len(reader.pages),2)
    def test_invitation_packet_paginates_long_table_without_losing_agenda_bookmarks(self):
        kind = TemplateKind.objects.create(organization=self.org, name="Beschluss")
        phrases = " ".join(f"Hinweis{i:03d} zur geplanten Maßnahme." for i in range(160))
        markdown = "| Punkt | Ausführung |\n| --- | --- |\n| Sachstand | " + phrases + " |"
        paper = Template.objects.create(
            organization=self.org, kind=kind, author=self.clerk,
            subject="Wegesanierung", markdown=markdown, state="ready",
        )
        archive(paper, self.clerk, "Bereitgestellt")
        save_item(self.c, self.meeting.pk, 1, {
            "title": "Wegesanierung", "position": 1, "public": True, "template": paper,
        })
        self.meeting.refresh_from_db()
        invitation = issue(self.c, self.meeting.pk, self.meeting.version)
        reader = PdfReader(io.BytesIO(packet(invitation.snapshot, self.c)))
        pages = [page.extract_text() for page in reader.pages]
        table_pages = [text for text in pages if "Ausführung" in text]
        self.assertGreater(len(table_pages), 1)
        self.assertIn("Hinweis000", table_pages[0])
        self.assertIn("Hinweis159", table_pages[-1])
        self.assertTrue(all("Punkt" in text for text in table_pages))
        targets = {entry.title: reader.get_destination_page_number(entry) for entry in reader.outline}
        self.assertGreaterEqual(targets["Tagesordnung"], 1)
        self.assertTrue(any("Wegesanierung" in name for name in targets))
        self.assertTrue(any("/Annots" in page for page in reader.pages))

    def test_calendar_escaped_and_utc(self):
        data=meeting_snapshot(self.meeting);data['title']='Sitzung\r\nATTENDEE:evil'
        result=calendar(data)
        self.assertIn(b'BEGIN:VCALENDAR',result);self.assertNotIn(b'\r\nATTENDEE:evil',result);self.assertIn(b'DTSTART:',result)
    def test_mail_worker_uses_fixed_recipient_snapshot(self):
        self.item();self.invite();call_command('invitation_worker')
        self.assertTrue(mail.outbox);self.assertTrue(all('GEHEIMER' not in m.body for m in mail.outbox))
        self.assertTrue(InvitationDelivery.objects.filter(delivered_at__isnull=False).exists())
    def test_recipient_cannot_download_after_revocation(self):
        self.item();inv=self.invite();self.c.revoked_at=timezone.now();self.c.save()
        self.assertEqual(self.client.get(f'/einladungen/{inv.pk}/pdf/').status_code,403)
