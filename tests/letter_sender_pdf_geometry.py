"""Independent coordinates from actual downloaded PDF text-show operators."""
import json
import sys
from io import BytesIO
from pypdf import PdfReader
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import getAscentDescent, stringWidth

def verify(data,sender,fmt):
    reader=PdfReader(BytesIO(data))
    assert len(reader.pages)==1 if fmt=="anschreiben" else len(reader.pages)>=2
    page=reader.pages[0]
    width,height=float(page.mediabox.width),float(page.mediabox.height)
    assert abs(width/mm-210)<0.02 and abs(height/mm-297)<0.02
    runs=[];font=[None,0.]
    def operand_before(op,args,cm,tm):
        if op==b"Tf":
            font[:]=[str(args[0]),float(args[1])]
        if op!=b"Tj":
            return
        text=args[0].decode("cp1252") if isinstance(args[0],bytes) else str(args[0])
        x=float(tm[4])*float(cm[0])+float(tm[5])*float(cm[2])+float(cm[4])
        y=float(tm[4])*float(cm[1])+float(tm[5])*float(cm[3])+float(cm[5])
        runs.append((text,x/mm,(height-y)/mm,font[0],font[1]))
    text=page.extract_text(visitor_operand_before=operand_before)
    header=[r for r in runs if 10<=r[2]<45 and r[0].strip()]
    assert header, "Missing PDF sender text runs"
    normalize=lambda s:"".join(s.split())
    assert normalize("".join(r[0] for r in header))==normalize(sender), ("Sender omitted/truncated in header", len(sender), [(r[0][:20],len(r[0]),r[1],r[2],r[3],r[4]) for r in header])
    fonts=sorted(set(r[4] for r in header))
    assert len(fonts)==1 and 10<=fonts[0]<=17, fonts
    assert (fonts[0]==17) if sender=="Musterverband" else (fonts[0]<17)
    lower=0.;upper=300.;right=0.
    for content,x,baseline,font_name,size in header:
        # The sender renderer uses Helvetica-Bold; independently measure each
        # actual PDF line with the corresponding standard PDF font metrics.
        ascent,descent=getAscentDescent("Helvetica-Bold",size)
        top=baseline-ascent/mm
        bottom=baseline-descent/mm
        end=x+stringWidth(content,"Helvetica-Bold",size)/mm
        upper=min(upper,top);lower=max(lower,bottom);right=max(right,end)
        assert 14.5<=top and bottom<=40.1,(content[:12],top,bottom)
        assert 24.9<=x and end<=195.1,(x,end)
    recipient=[run for run in runs if "Fiktives Mitglied" in run[0]]
    assert recipient and all(r[2]>53 for r in recipient)
    assert "Einladung zur Sitzung" in text and "Sitzungsort: Fiktiver Saal" in text and "Mara Muster" in text
    assert "Umbenannte fiktive Gemeinde" not in text
    return dict(pages=len(reader.pages),font=fonts[0],top=round(upper,3),bottom=round(lower,3),right=round(right,3),
        text=" ".join(text.split("Seite 1 /")[0].split()))
if __name__=="__main__":
    print(json.dumps(verify(sys.stdin.buffer.read(),sys.argv[1],sys.argv[2])))
