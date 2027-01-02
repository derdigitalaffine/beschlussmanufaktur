"""Check quote boundaries and geometry in actual browser-downloaded artifacts."""
import io,json,re,sys
from pypdf import PdfReader
from docx import Document
PHRASES=[
    ("Eigener Beginn.",0),("Erstes Zitat.",1),("Zweiter Absatz.",1),("Inneres Zitat.",2),
    ("Äußeres Ende.",1),("Eigener Schluss.",0),("Getrenntes Zitat mit Fett & Text.",1),("Eigener Abschluss.",0),
    ("Tiefes Zitat.",6),("Eigener Tiefennachtrag.",0),("Langzitatbeginn.",1),("Langzitatende.",1),("Eigener Endabsatz.",0),
]
TOKENS=[f"Q{i:04d}Z" for i in range(1,701)]
def verify(data,fmt):
    if fmt=="docx":
        doc=Document(io.BytesIO(data))
        matching=[]
        for p in doc.paragraphs:
            for marker,depth in PHRASES:
                if marker in p.text:
                    matching.append(marker)
                    assert p.style.name==("Quote" if depth else "Normal"),(marker,p.style.name)
                    assert (p.paragraph_format.left_indent.pt==14*depth) if depth else (p.paragraph_format.left_indent is None)
            if "Langzitatbeginn." in p.text:assert re.findall(r"Q\d{4}Z",p.text)==TOKENS
        assert matching==[m for m,_ in PHRASES],matching
        return dict(paragraphs=len(matching),tokens=len(TOKENS))
    reader=PdfReader(io.BytesIO(data))
    pages=[];positions={};token_pages=[];token_positions=[]
    for page_index,page in enumerate(reader.pages):
        def visitor(text,cm,tm,font,size):
            x=cm[4]+tm[4]*cm[0]+tm[5]*cm[2]
            name=str(font.get("/BaseFont","")) if font else ""
            for marker,_ in PHRASES:
                if marker in text:positions.setdefault(marker,[]).append((page_index,x,name))
            if re.search(r"Q\d{4}Z",text):token_positions.append((page_index,x,name))
        text=page.extract_text(visitor_text=visitor)
        pages.append(text)
        if re.search(r"Q\d{4}Z",text):token_pages.append(page_index)
    text="\n".join(pages)
    assert re.findall(r"Q\d{4}Z",text)==TOKENS
    assert len(token_pages)>1
    assert all(text.count(marker)==1 for marker,_ in PHRASES)
    assert sorted([m for m,_ in PHRASES],key=text.index)==[m for m,_ in PHRASES]
    if fmt=="packet":assert "Fiktiver Zitat-TOP" in text
    assert all(len(positions[marker])==1 for marker,_ in PHRASES)
    base_x=positions[PHRASES[0][0]][0][1]
    measured=[]
    for marker,depth in PHRASES:
        _,x,font=positions[marker][0]
        assert abs(x-base_x-14*depth)<0.6,(marker,x,base_x,depth)
        assert ("Oblique" in font) if depth else ("Oblique" not in font),(marker,font)
        measured.append(round(x-base_x,3))
    assert all(abs(x-base_x-14)<0.6 and "Oblique" in font for _,x,font in token_positions)
    return dict(pages=len(reader.pages),tokens=len(TOKENS),tokenPages=len(token_pages),indents=measured)
if __name__=="__main__":
    print(json.dumps(verify(sys.stdin.buffer.read(),sys.argv[1])))
