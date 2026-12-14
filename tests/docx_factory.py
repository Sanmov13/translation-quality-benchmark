"""Generate real, minimal OOXML packages for import checks."""
import io
import zipfile
import xml.etree.ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
ET.register_namespace('w', W[1:-1])


def paragraph(text):
    node = ET.Element(W+'p')
    # Split runs and include hyperlinks: formatting must not split segments.
    for index, char in enumerate(text):
        parent = ET.SubElement(node, W+'hyperlink') if index % 2 else node
        run = ET.SubElement(parent, W+'r')
        if char in '\n\t':
            ET.SubElement(run, W+('br' if char == '\n' else 'tab'))
        else:
            t = ET.SubElement(run, W+'t', {'{http://www.w3.org/XML/1998/namespace}space': 'preserve'})
            t.text = char
    return node


def package(nodes):
    root = ET.Element(W+'document')
    body = ET.SubElement(root, W+'body')
    body.extend(nodes)
    ET.SubElement(body, W+'sectPr')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr('_rels/.rels', '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml', ET.tostring(root, encoding='utf-8', xml_declaration=True))
    return output.getvalue()


def paragraphs_docx(texts):
    return package([paragraph(text) for text in texts])


def table_docx(rows):
    table = ET.Element(W+'tbl')
    for row in rows:
        tr = ET.SubElement(table, W+'tr')
        for value in row:
            cell = ET.SubElement(tr, W+'tc')
            for part in value.split('\n'):
                cell.append(paragraph(part))
    return package([table])
