"""Check actual browser-downloaded PDF or DOCX artifact, not renderer source."""
import io,json,re,sys
from pypdf import PdfReader
from docx import Document

def verify(data,fmt,cols,count):
    def marker(row,col):return f"R{row:02d}S{col:02d}"
    expected_long=[f"L{i:04d}Z" for i in range(1,241)]
    if fmt=="docx":
        document=Document(io.BytesIO(data))
        assert len(document.tables)==1
        table=document.tables[0]
        assert len(table.rows)==count+1 and len(table.columns)==cols
        assert [c.text for c in table.rows[0].cells]==[f"K{i:02d}" for i in range(1,cols+1)]
        for row in range(1,count+1):
            for col in range(1,cols+1):
                cell=table.rows[row].cells[col-1].text
                if cols==17 and row==2 and col==7:
                    assert cell.startswith(marker(row,col)) and "Änderung &" in cell and "Prüfung" in cell
                    assert re.findall(r"L\d{4}Z",cell)==expected_long and "Schlussmarke" in cell
                else: assert cell==marker(row,col)
        return dict(rows=count,cols=cols)
    reader=PdfReader(io.BytesIO(data));pages=[];positions={}
    for n,page in enumerate(reader.pages):
        def visitor(text,cm,tm,font,size):
            x=cm[4]+tm[4]*cm[0]+tm[5]*cm[2]
            y=cm[5]+tm[4]*cm[1]+tm[5]*cm[3]
            v=text.strip()
            if v:positions.setdefault(v,[]).append((n,x,y))
        pages.append(page.extract_text(visitor_text=visitor))
    text="\n".join(pages)
    for row in range(1,count+1):
        for col in range(1,cols+1):
            assert text.count(marker(row,col))==1,(row,col)
    assert text.index("Einleitung vor der Tabelle.")<text.index(marker(1,1))
    assert text.index(marker(count,cols))<text.index("Schluss nach der Tabelle.")
    if fmt=="packet":assert "Fiktiver Tabellen-TOP" in text
    if cols<=8:assert "Tabellenteil" not in text and "Zeile" not in text
    else:
        panels=(cols+4)//5
        for part,start in enumerate(range(1,cols+1,5),1):
            end=min(start+4,cols)
            assert f"Tabellenteil {part} von {panels} · Spalten {start}–{end}" in text
            # Every panel contains the row ordinal to the left of the
            # corresponding markers on a short source row.
            row=3 if count<10 else 15
            points=[positions[marker(row,col)][0] for col in range(start,end+1)]
            pg,x,y=points[0]
            assert all(p==pg and abs(cy-y)<0.6 for p,cx,cy in points)
            assert [cx for _,cx,_ in points]==sorted(cx for _,cx,_ in points)
            assert len({round(cx) for _,cx,_ in points})==len(points)
            assert any(p==pg and nx<x and abs(ny-y)<0.6 for p,nx,ny in positions[str(row)])
        if cols==9:assert sum("K01" in p for p in pages)>=2 and sum("K06" in p for p in pages)>=2
        if cols==17:
            assert re.findall(r"L\d{4}Z",text)==expected_long and text.count("Schlussmarke")==1
            longpages=[p for p in pages if re.search(r"L\d{4}Z",p)]
            assert len(longpages)>1 and all("K06" in p and "K10" in p and "Teil 2/4" in p for p in longpages)
    return dict(pages=len(pages),rows=count,cols=cols)
if __name__=="__main__":
    print(json.dumps(verify(sys.stdin.buffer.read(),sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))))
