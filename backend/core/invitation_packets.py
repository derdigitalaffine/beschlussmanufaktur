import io,hashlib
from datetime import UTC,date
from django.core.exceptions import PermissionDenied,ValidationError
from pypdf import PdfReader,PdfWriter
from pypdf.annotations import Link
from pypdf.generic import BooleanObject, Fit, NameObject, TextStringObject
from reportlab.pdfgen import canvas
from PIL import Image,ImageOps
from docx import Document
from .models import Attachment,Template
from .templates_service import template_access
from .document_export import blocks,export
from .pdf_presentation import DOCUMENT_LANGUAGE
from .agenda_numbering import display_label
from .invitation_letter import LETTER_LAYOUT, invitation_time, render_invitation_letter

def calendar(data):
    from django.utils.dateparse import parse_datetime
    def esc(value):return str(value).replace('\\','\\\\').replace('\r','').replace('\n','\\n').replace(';','\\;').replace(',','\\,')
    def utc(value):return parse_datetime(value).astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')
    lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Beschlussmanufaktur//Sitzung//DE','BEGIN:VEVENT','UID:'+esc(data['id'])+'@beschlussmanufaktur','DTSTAMP:'+utc(data['starts_at']),'DTSTART:'+utc(data['starts_at']),'DTEND:'+utc(data['ends_at']),'SUMMARY:'+esc(data['title']),'LOCATION:'+esc(data['location']),'END:VEVENT','END:VCALENDAR']
    # Fold by UTF-8 byte lengths; CRLF injection is escaped above.
    folded=[]
    for line in lines:
        current=''
        for char in line:
            if len((current+char).encode())>73:folded.append(current);current=' '+char
            else:current+=char
        folded.append(current)
    return ('\r\n'.join(folded)+'\r\n').encode()

def attachment_pdf(binary,name,media):
    if media=='application/pdf':
        reader=PdfReader(io.BytesIO(binary))
        if reader.is_encrypted:raise ValidationError('Verschlüsselte PDF kann nicht in die Gesamtmappe aufgenommen werden.')
        if len(reader.pages)>500:raise ValidationError('Anlage hat mehr als 500 Seiten.')
        return binary
    if media=='text/plain':text=binary.decode('utf-8')
    elif 'wordprocessingml' in media:
        doc=Document(io.BytesIO(binary));text='\n\n'.join(p.text for p in doc.paragraphs)
        for table in doc.tables:text+='\n\n'+'\n'.join(' | '.join(c.text for c in row.cells) for row in table.rows)
    elif media in ('image/png','image/jpeg'):
        with Image.open(io.BytesIO(binary)) as image:
            if image.width * image.height > 15000000:
                raise ValidationError('Bild überschreitet die erlaubte Pixelzahl.')
            if getattr(image, 'n_frames', 1) != 1:
                raise ValidationError('Mehrbildanlage kann nicht vollständig als Einzelbild ausgegeben werden. Bitte eine PDF-Anlage verwenden.')
            oriented = ImageOps.exif_transpose(image)
            if oriented.mode in ('RGBA', 'LA', 'PA', 'P') or 'transparency' in oriented.info:
                rgba = oriented.convert('RGBA')
                paper = Image.new('RGBA', rgba.size, 'white')
                paper.alpha_composite(rgba)
                rgb = paper.convert('RGB')
            else:
                rgb = oriented.convert('RGB')
            output = io.BytesIO()
            rgb.save(output, format='PDF')
            return output.getvalue()
    else:raise ValidationError('Anlage kann nicht als PDF ausgegeben werden.')
    return export(name,text,'pdf')[0]

def letter_pdf(data):
    return render_invitation_letter(data)


def packet_parts(data):
    """Build trusted navigation separately from the stored document text."""
    when = invitation_time(data)
    letter = data.get("letter")
    agenda_heading = ("internal_heading", ("bm-agenda-1", "Tagesordnung"))
    if letter and letter.get("layout") == LETTER_LAYOUT:
        parts = [agenda_heading, ("p", f"{data['committee']} · {when}"),
                 ("p", f"Sitzungsort: {data['location']}")]
    elif letter:
        date_label = date.fromisoformat(letter["issued_on"]).strftime("%d.%m.%Y")
        subject = "Einladung zur Sitzung" if letter["revision"] == 1 else "Einladung zur Sitzung · aktualisierte Fassung"
        parts = [
            ("h2", subject),
            ("p", f"{data['organization']} · {data['committee']}"),
            ("p", f"Ausgestellt am {date_label} · Fassung {letter['revision']}"),
            ("p", "Guten Tag,"),
            ("p", f"hiermit lade ich Sie zur folgenden Sitzung ein: {data['title']}."),
            ("p", f"Termin: {when}"),
            ("p", f"Sitzungsort: {data['location']}"),
            ("p", "Die Tagesordnung ist Bestandteil dieses Anschreibens."),
        ]
        if letter["shortened"]:
            parts.append(("h3", "Hinweis zur verkürzten Einladungsfrist"))
            parts.append(("p", "Wegen Dringlichkeit wird die Einladungsfrist verkürzt (§ 34 Abs. 3 GemO Rheinland-Pfalz)."))
        parts.append(("p", "Mit freundlichen Grüßen"))
        if letter["chair_name"]:
            parts.append(("p", letter["chair_name"]))
        parts.append(("p", "Vorsitz des Gremiums"))
        parts.append(agenda_heading)
    else:
        # A legacy snapshot never gains a new date, signatory or urgency statement.
        parts = [("h2", "Einladung"), ("p", data["committee"]),
                 ("p", f"Termin: {when}"), ("p", f"Ort: {data['location']}"),
                 agenda_heading]
    indexed = list(enumerate(data["items"], 1))
    groups = ((True, "Öffentlicher Teil"), (False, "Nichtöffentlicher Teil")) if letter else ((None, ""),)
    for visibility, heading in groups:
        items = [(index, item) for index, item in indexed if visibility is None or item["public"] == visibility]
        if not items:
            continue
        if heading:
            parts.append(("h3", heading))
        for index, item in items:
            top_label = display_label(item)
            label = f"{top_label} · {item['title']}"
            if not letter:
                label += " (öffentlich)" if item["public"] else " (nichtöffentlich)"
            parts.append(("internal_link", (f"bm-top-{index}", label)))
            if item.get("template"):
                parts.append(("internal_link", (f"bm-paper-{index}", f"Vorlage zu {top_label} · {item['template']['subject']}")))
    for index, item in enumerate(data["items"], 1):
        parts.append(("internal_heading", (f"bm-top-{index}", f"{display_label(item)} · {item['title']}")))
        parts.extend(blocks(item["markdown"]))
        if template := item.get("template"):
            number = f"{template['number']} · " if template["number"] else ""
            parts.append(("internal_subheading", (f"bm-paper-{index}",
                f"{number}{template['subject']} · Fassung {template['version']}")))
            parts.extend(blocks(template["markdown"]))
    return parts


def _trusted_jumps(reader, page_offset=0):
    """Extract internal page coordinates from our own ReportLab output only."""
    indices = {page.indirect_reference.idnum: index for index, page in enumerate(reader.pages)}
    for index, page in enumerate(reader.pages):
        for ref in page.get("/Annots", ()):
            link = ref.get_object()
            dest = link.get("/Dest", ())
            if link.get("/Subtype") != "/Link" or len(dest) != 5 or dest[1] != "/XYZ":
                continue
            target = indices.get(getattr(dest[0], "idnum", None))
            if target is not None:
                yield index + page_offset, Link(rect=tuple(map(float, link["/Rect"])), target_page_index=target + page_offset,
                                  fit=Fit.xyz(left=float(dest[2]), top=float(dest[3])))


def packet(data,context=None,asset_loader=None):
    files=[];seen=set();metadata=[]
    for item in data['items']:
        template=item.get('template')
        if not template:continue
        if context:
            obj=Template.objects.get(pk=template['id'])
            if not template_access(context,'export',obj):raise PermissionDenied('Aktuelle Rechte erlauben diese archivierte Unterlage nicht mehr.')
        for meta in template['attachments']:
            if meta['id'] in seen:continue
            seen.add(meta['id'])
            if not meta['checked']:raise ValidationError('Ungeprüfte Anlage im Versandstand.')
            if asset_loader:binary=asset_loader(meta)
            else:
                obj=Attachment.objects.get(pk=meta['id'],digest=meta['digest'])
                with obj.file.open('rb') as file:binary=file.read()
            if hashlib.sha256(binary).hexdigest()!=meta['digest']:raise ValidationError('Prüfsumme einer Anlage stimmt nicht.')
            media = meta['media_type']
            converted = PdfReader(io.BytesIO(attachment_pdf(binary, meta['name'], media)))
            # Only our text renderer reserves space for the packet footer.
            has_footer_space = media == 'text/plain' or 'wordprocessingml' in media
            files.append((meta['name'], converted, has_footer_space))
    letter = data.get("letter") or {}
    prefix = []
    if letter.get("layout") == LETTER_LAYOUT:
        prefix.append(PdfReader(io.BytesIO(letter_pdf(data))))
    offset = len(prefix)  # One DIN letter page precedes all existing agenda and attachment destinations.
    parts = packet_parts(data)
    base=export(data['title'],'','pdf',organization_id=data.get('organization_id'),pdf_parts=parts,number_pages=False)[0]
    # Resolve page references after rendering; iterate until the cover page count stabilizes.
    for attempt in range(4):
        base_count=len(PdfReader(io.BytesIO(base)).pages);start=offset+base_count+1
        metadata=[]
        for name, reader, _ in files:
            count = len(reader.pages)
            metadata.append(f'{name} · Seiten {start}–{start+count-1}')
            start += count
        base=export(data['title'],'','pdf',metadata=metadata,organization_id=data.get('organization_id'),pdf_parts=parts,number_pages=False)[0]
        if len(PdfReader(io.BytesIO(base)).pages)==base_count:break
    else:
        raise ValidationError("Seitenverweise der Gesamtmappe sind nicht stabil.")
    writer=PdfWriter()
    own = PdfReader(io.BytesIO(base))
    jumps = list(_trusted_jumps(own, offset))
    preserve_footer = set()
    for reader, has_footer_space in ([(reader, True) for reader in prefix + [own]]
                                    + [(reader, stamp) for _, reader, stamp in files]):
        if not has_footer_space:
            start = len(writer.pages)
            preserve_footer.update(range(start, start + len(reader.pages)))
        for page in reader.pages:
            page.pop("/Annots", None)
        writer.append(reader,import_outline=False,excluded_fields=["/Annots", "/AA", "/A"])
    total=len(writer.pages)
    if total>2000:raise ValidationError('Gesamtmappe überschreitet 2000 Seiten.')
    for index,page in enumerate(writer.pages):
        # Remove document actions from assembled copies; original files remain unchanged.
        for action in ['/AA','/A']:page.pop(action,None)
        page.pop('/Annots',None)
        if index in preserve_footer:
            continue
        stamp=io.BytesIO();c=canvas.Canvas(stamp,pagesize=(float(page.mediabox.width),float(page.mediabox.height)))
        c.setFillColorRGB(1,1,1);c.rect(0,10,float(page.mediabox.width),24,fill=1,stroke=0);c.setFillColorRGB(0,0,0);c.setFont('Helvetica',9);c.drawRightString(float(page.mediabox.width)-35,20,f'Seite {index+1} / {total}');c.save()
        page.merge_page(PdfReader(io.BytesIO(stamp.getvalue())).pages[0])
    for key in ['/OpenAction','/AA','/AcroForm','/Names','/Outlines','/Threads','/StructTreeRoot']:writer._root_object.pop(key,None)
    for page_index, link in jumps:
        writer.add_annotation(page_index, link)
    if prefix:
        writer.add_outline_item("Anschreiben", 0)
    # Rebuild only our agenda/section bookmarks as local destinations, never
    # copy an outline, action or catalog from an uploaded attachment.
    for destination in own.outline:
        page_index = own.get_destination_page_number(destination)
        if destination.typ == "/XYZ" and page_index is not None and 0 <= page_index < len(own.pages):
            writer.add_outline_item(destination.title, page_index + offset,
                                    fit=Fit.xyz(left=float(destination.left), top=float(destination.top)))
    writer.root_object[NameObject("/Lang")] = TextStringObject(DOCUMENT_LANGUAGE)
    writer.create_viewer_preferences()[NameObject("/DisplayDocTitle")] = BooleanObject(True)
    writer.add_metadata({'/Title':data['title'],'/Author':'Beschlussmanufaktur','/Subject':'Sitzungsunterlagen'})
    output=io.BytesIO();writer.write(output);return output.getvalue()
