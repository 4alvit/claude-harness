"""Real Office conversion and bounded document delivery regressions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from test_artifacts import MODULE, ROOT, RUNTIME
from unittest import mock

SOFFICE=os.environ.get('HARNESS_TEST_SOFFICE','')

class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name).resolve()
        self.work=self.root/'work'; self.out=self.root/'out'; self.work.mkdir(); self.out.mkdir()
        self.env=dict(os.environ,CLAUDE_HARNESS_WORKDIR=str(self.work),CLAUDE_HARNESS_ARTIFACT_DIR=str(self.out))
        if SOFFICE: self.env['HARNESS_SOFFICE']=SOFFICE
    def tearDown(self): self.tmp.cleanup()
    def call(self,name,args,success=True):
        run=subprocess.run([str(ROOT/'artifacts/artifacts-mcp'),'call',name,'--arguments',json.dumps(args)],env=self.env,capture_output=True,text=True,timeout=50)
        result=json.loads(run.stdout); self.assertEqual(not result['isError'],success,result)
        return json.loads(result['content'][0]['text'])
    def create(self,fmt,spec):
        return self.call('artifact_create',{'format':fmt,'filename':'source.'+fmt,'spec':spec})['path']
    def test_static_diagram_escapes_markup_and_refuses_missing_nodes(self):
        result=self.call('artifact_diagram',{'filename':'flow.svg','title':'A < B','nodes':[{'id':'a','label':'<script>alert(1)</script>'},{'id':'b','label':'Review'}],'edges':[{'from':'a','to':'b','label':'Check'}]})
        root=ET.parse(result['path']).getroot()
        self.assertEqual(root.tag,'{http://www.w3.org/2000/svg}svg')
        self.assertNotIn('<script>',Path(result['path']).read_text())
        self.assertEqual(result['javascript_bytes'],0)
        self.call('artifact_diagram',{'filename':'other.svg','title':'X','nodes':[{'id':'a','label':'A'}],'edges':[{'from':'a','to':'missing'}]},False)
        self.assertFalse((self.out/'other.svg').exists())
    def test_converter_unavailable_does_not_write(self):
        path=self.create('docx',{'title':'Test','sections':[{'paragraphs':['text']}]})
        self.env['HARNESS_SOFFICE']='/missing/converter'
        result=self.call('artifact_office_convert',{'path':path,'operation':'pdf','filename':'converted.pdf'},False)
        self.assertEqual(result['code'],'CONVERTER_UNAVAILABLE')
        self.assertFalse((self.out/'converted.pdf').exists())
    @unittest.skipUnless(RUNTIME.exists(),'Artifact runtime unavailable')
    def test_sheet_pages_cover_every_cell_with_same_hash(self):
        rows=[['X'*1100 for _ in range(8)] for _ in range(10)]
        path=self.create('xlsx',{'sheets':[{'name':'Data','rows':rows}]})
        offset=0; cells=[]; hashes=set()
        while offset is not None:
            page=self.call('artifact_sheet_read',{'path':path,'sheet':'Data','range':'A1:H10','offset':offset,'max_chars':4000})
            cells.extend(x['coordinate'] for x in page['cells']); hashes.add(page['source_sha256']); offset=page['next_offset']
            self.assertLess(len(json.dumps(page)),8000)
        self.assertEqual(len(cells),80); self.assertEqual(len(set(cells)),80); self.assertEqual(len(hashes),1)
    @unittest.skipUnless(SOFFICE and Path(SOFFICE).is_file(),'Set HARNESS_TEST_SOFFICE for real LibreOffice fixture')
    def test_real_docx_and_pptx_convert_and_render(self):
        for fmt,spec in [('docx',{'title':'Office proof','sections':[{'paragraphs':['DELIVERY-COUNT-37']}]}),('pptx',{'slides':[{'title':'Office proof','bullets':['DELIVERY-COUNT-37']}]})]:
            source=self.create(fmt,spec)
            result=self.call('artifact_office_convert',{'path':source,'operation':'pdf','filename':fmt+'.pdf'})
            self.assertGreater(result['pages'],0); self.assertFalse(result['visually_verified'])
            text=self.call('artifact_inspect',{'path':result['path']})['text']
            # PDF extractors can insert spaces between positioned glyph runs
            # with different platform fonts; the marker's characters must survive.
            self.assertIn('DELIVERY-COUNT-37',''.join(text.split()))
            render=self.call('artifact_render_pdf',{'path':result['path'],'page':1,'filename':fmt+'.png'})
            self.assertGreater(render['width'],100)
    @unittest.skipUnless(SOFFICE and Path(SOFFICE).is_file(),'Set HARNESS_TEST_SOFFICE for real LibreOffice fixture')
    def test_recalculation_checks_cache_and_refuses_external_formula(self):
        script="from openpyxl import Workbook; import sys; w=Workbook(); s=w.active; s['A1']=2; s['A2']=3; s['A3']='=SUM(A1:A2)'; w.save(sys.argv[1])"
        path=self.work/'calc.xlsx'
        subprocess.run([str(RUNTIME),'-c',script,str(path)],check=True)
        result=self.call('artifact_office_convert',{'path':str(path),'operation':'recalculate','filename':'calculated.xlsx'})
        page=self.call('artifact_sheet_read',{'path':result['path'],'range':'A3'})
        self.assertEqual(page['cells'][0]['cached_value'],5)
        self.assertTrue(result['formula_caches_verified'])
        bad=script.replace('=SUM(A1:A2)','=WEBSERVICE("https://example.com")')
        subprocess.run([str(RUNTIME),'-c',bad,str(path)],check=True)
        result=self.call('artifact_office_convert',{'path':str(path),'operation':'recalculate','filename':'bad.xlsx'},False)
        self.assertEqual(result['code'],'UNSAFE_FORMULA')
        self.assertFalse((self.out/'bad.xlsx').exists())


class ConversionPackageBoundaryTests(unittest.TestCase):
    def check_parts(self, parts):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "parts.docx"
            with zipfile.ZipFile(source, "w") as archive:
                for name, content in parts.items():
                    archive.writestr(name, content)
            return MODULE.validate_conversion_package(source, "docx")

    def test_split_external_field_instructions_are_rejected(self):
        for instruction in ("DDEAUTO", "INCLUDETEXT", "INCLUDEPICTURE", "LINK"):
            with self.subTest(instruction=instruction), self.assertRaises(MODULE.ArtifactError) as raised:
                runs = "".join("<w:r><w:instrText>" + character + "</w:instrText></w:r>" for character in instruction)
                self.check_parts({"word/document.xml": '<w:document xmlns:w="urn:word"><w:p><w:instrText>PAGE</w:instrText><w:fldChar w:fldCharType="end"/><w:fldChar w:fldCharType="begin"/>' + runs + '<w:r><w:instrText> target</w:instrText></w:r></w:p></w:document>'})
            self.assertEqual(raised.exception.code, "UNSAFE_CONVERSION")

    def test_internal_active_parts_are_rejected(self):
        parts = [
            {"word/media/picture.svg": '<svg xmlns="http://www.w3.org/2000/svg"><image href="file:///private/example"/></svg>'},
            {"word/fragment.html": '<img src="https://outside.invalid/image">'},
            {"[Content_Types].xml": '<Types><Override PartName="/word/media/picture.bin" ContentType="image/svg+xml"/></Types>'},
            {"word/document.xml": '<w:document xmlns:w="urn:word"><w:altChunk/></w:document>'},
            {"word/_rels/document.xml.rels": '<Relationships><Relationship Type="http://schemas.microsoft.com/office/2006/relationships/vbaProject" Target="innocent.bin"/></Relationships>'},
            {"word/_rels/document.xml.rels": '<Relationships><Relationship Type="image" Target="file:///private/example"/></Relationships>'},
        ]
        for entries in parts:
            with self.subTest(parts=list(entries)), self.assertRaises(MODULE.ArtifactError) as raised:
                self.check_parts(entries)
            self.assertEqual(raised.exception.code, "UNSAFE_CONVERSION")

    def test_ordinary_page_fields_and_internal_images_remain_valid(self):
        self.assertEqual(self.check_parts({
            "word/document.xml": '<w:document xmlns:w="urn:word"><w:instrText> PAGE </w:instrText><w:instrText> NUMPAGES </w:instrText></w:document>',
            "word/_rels/document.xml.rels": '<Relationships><Relationship Type="image" Target="media/picture.png"/></Relationships>',
            "word/media/picture.png": b"fixture",
        }), {})
