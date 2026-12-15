"""Build the portable plugin from this checkout. Only explicitly listed files ship."""
from pathlib import Path
import json
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'chatgpt'/'fal-studio'
MODULES='billing budget catalog contracts core cost_policy media multimodal native_photo pricing privacy quotes discovery rate_card routing specialists studio'.split()


def build(path):
    version=json.loads((SOURCE/'plugin.json').read_text('utf8'))['version']
    with zipfile.ZipFile(path,'x',zipfile.ZIP_DEFLATED) as out:
        for name in ['plugin.json','mcp.json','server.py','skills/fal-images/SKILL.md']:
            out.write(SOURCE/name,name)
        out.write(ROOT/'LICENSE','LICENSE')
        out.writestr('bridge/__init__.py','')
        for file in [f'{m}.py' for m in MODULES]+['data/model-contracts.json','data/photo-controls.json']:
            out.write(ROOT/file,'bridge/'+file)
    print(path,version)


if __name__=='__main__':
    build(sys.argv[1])
