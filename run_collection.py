"""Run the tested collection service without replacing the installed application."""
import argparse
import json
import time
import shutil
from pathlib import Path
from collection_service import create_collection_plan, copy_collection
from media_services import _json, _sig

WORK = Path(__file__).resolve().parent
PLAN = WORK / 'collection-real-plan.json'
STATUS = WORK / 'collection-real-status.json'

def separate_appledouble(plan):
    """Preserve AppleDouble resource forks as metadata, not displayable photos."""
    plan = dict(plan)
    destination = Path(plan['destination'])
    if destination.exists():
        raise FileExistsError('Normalize only before creating the destination.')
    roots = [Path(root).resolve() for root in plan['roots']]
    items = []
    moved = 0
    metadata_count = 0
    for item in plan['items']:
        source = Path(item['source'])
        resource = False
        if source.name.startswith('._'):
            if list(_sig(source)) != item['signature']:
                raise OSError('Source changed: ' + str(source))
            with source.open('rb') as stream:
                resource = stream.read(4) == bytes.fromhex('00051607')
        if item['support']:
            items.append(item)
            if resource:metadata_count += 1
            continue
        if not resource:
            items.append(item)
            continue
        for equivalent in item['equivalent_sources']:
            path = Path(equivalent).resolve()
            number, root = next((n, r) for n, r in enumerate(roots, 1) if path.is_relative_to(r))
            clone = dict(item, source=str(path), signature=list(_sig(path)), support=True,
                         relative=str(Path('_metadata') / f'source-{number:02d}' / path.relative_to(root)),
                         equivalent_sources=[str(path)])
            items.append(clone)
            moved += 1
            metadata_count += 1
    plan['items'] = items
    plan['source_media_files'] -= moved
    plan['unique_media_files'] = sum(not item['support'] for item in items)
    plan['support_files'] = sum(item['support'] for item in items)
    plan['bytes'] = sum(item['size'] for item in items)
    plan['remaining_bytes'] = plan['bytes']
    plan['free_bytes'] = shutil.disk_usage(destination.parent).free
    plan['can_copy'] = plan['free_bytes'] >= plan['remaining_bytes'] + 512*1024*1024
    plan['appledouble_metadata_files'] = metadata_count
    return plan

class Progress:
    def __init__(self):
        self.last = 0
    def __call__(self, message):
        pass
    def detail(self, event):
        now = time.monotonic()
        if now - self.last < 5 and event['stage_id'] != 'complete':
            return
        self.last = now
        _json(STATUS, event)
        print(json.dumps(event, ensure_ascii=False), flush=True)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['plan', 'normalize', 'copy'])
    parser.add_argument('--source',nargs='+',help='Исходные каталоги для режима plan')
    parser.add_argument('--target',help='Новая папка коллекции для режима plan')
    args = parser.parse_args()
    if args.mode=='plan' and (not args.source or not args.target):parser.error('Для plan укажите --source и --target')
    try:
        if args.mode == 'plan':
            result = create_collection_plan(
                args.source,args.target,progress=Progress())
            _json(PLAN, result)
            print(json.dumps({k:v for k,v in result.items() if k != 'items'}, ensure_ascii=False), flush=True)
        elif args.mode == 'normalize':
            plan = json.loads(PLAN.read_text(encoding='utf-8'))
            _json(WORK / 'collection-real-plan-before-metadata.json', plan)
            result = separate_appledouble(plan)
            _json(PLAN, result)
            print(json.dumps({k:v for k,v in result.items() if k != 'items'}, ensure_ascii=False), flush=True)
        else:
            plan = json.loads(PLAN.read_text(encoding='utf-8'))
            result = copy_collection(plan, progress=Progress())
            _json(WORK / 'collection-real-result.json', result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    except BaseException as error:
        _json(STATUS, dict(status='failed', error=repr(error), time=time.time()))
        raise
