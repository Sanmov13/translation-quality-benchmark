"""Write a blank, editable Word table without any company data."""
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from xml.sax.saxutils import escape

def template(path, headers):
    def row(values):
        return '<w:tr>'+''.join('<w:tc><w:p><w:r><w:t>'+escape(v)+'</w:t></w:r></w:p></w:tc>' for v in values)+'</w:tr>'
    borders=''.join(f'<w:{edge} w:val="single" w:sz="6" w:color="808080"/>' for edge in ('top','bottom','left','right','insideH','insideV'))
    grid='<w:gridCol w:w="1600"/>'*len(headers)
    with ZipFile(path,'x',ZIP_DEFLATED) as doc:
        doc.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        doc.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        doc.writestr('word/document.xml',f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tblPr><w:tblBorders>{borders}</w:tblBorders></w:tblPr><w:tblGrid>{grid}</w:tblGrid>{row(headers)}{row([""]*len(headers))}</w:tbl><w:p/></w:body></w:document>')

if __name__=='__main__':
    folder=Path(sys.argv[1] if len(sys.argv)>1 else 'templates')
    folder.mkdir(exist_ok=True,parents=True)
    template(folder/'corpus.docx',['id','en','ru','tr'])
    template(folder/'translations.docx',['id','source','reference','Model A','Model B'])
