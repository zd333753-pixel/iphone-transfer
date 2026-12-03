"""Offline completeness checks. No translation service or network access."""
import json
from pathlib import Path
import string

ROOT=Path(__file__).resolve().parents[1]/'translations'

def fields(value):return sorted(field for _,field,_,_ in string.Formatter().parse(value) if field is not None)

def main():
    base=json.loads((ROOT/'ru.json').read_text(encoding='utf-8'))
    languages=json.loads((ROOT/'languages.json').read_text(encoding='utf-8'))
    assert len(languages)==74
    for language in languages:
        code=language['code'];catalog=json.loads((ROOT/(code+'.json')).read_text(encoding='utf-8'))
        assert set(catalog)==set(base),code
        for key,value in catalog.items():
            assert isinstance(value,str) and value.strip(),(code,key)
            assert fields(value)==fields(key),(code,key)
            assert value.count('\n')==key.count('\n'),(code,key)
            assert any(c.isalpha() for c in value),(code,key)
            assert 'ZXQPH' not in value and 'ZXQITEM' not in value,(code,key)
        assert len({catalog[key] for key in ('Главная','Фото','Видео','Альбомы','Перенос','Инструменты')})==6,code
    print(f'{len(languages)} catalogs validated; {len(base)} messages in each.')

if __name__=='__main__':main()
