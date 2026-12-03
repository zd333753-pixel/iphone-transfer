"""Entry point: desktop shell or isolated legacy/desktop copy worker."""
from i18n import tr, tf
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
DEFAULT=str(Path.home()/'Pictures'/'iPhone Transfer')

async def worker(*args,**kwargs):
    # Import after the CLI language is activated, so worker messages match the UI.
    from engine import worker as phone_worker
    return await phone_worker(*args,**kwargs)
def read_status(path,previous=None):
    try:return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,ValueError):return previous

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--destination',default=DEFAULT)
    parser.add_argument('--limit-gb',type=float,default=0)
    parser.add_argument('--move',action='store_true')
    parser.add_argument('--worker',action='store_true')
    parser.add_argument('--start',action='store_true')
    parser.add_argument('--session-dir')
    parser.add_argument('--screenshot-dir')
    parser.add_argument('--no-phone-probe',action='store_true',help=tr('Не искать iPhone автоматически при работе с локальным архивом'))
    parser.add_argument('--export-request',help=tr('Выполнить отдельное проверяемое задание экспорта фотографий'))
    args=parser.parse_args()
    if os.environ.get('IPHONE_TRANSFER_LANGUAGE'):
        from i18n import activate
        activate(os.environ['IPHONE_TRANSFER_LANGUAGE'])
    if args.limit_gb<0:parser.error(tr('Лимит должен быть неотрицательным'))
    if args.export_request:
        if args.worker or args.move or args.start:parser.error(tr('Задание экспорта нельзя совмещать с операцией телефона'))
        try:
            job=json.loads(Path(args.export_request).read_text(encoding='utf-8'))
            if job.get('operation')!='photo_export' or not isinstance(job.get('paths'),list) or not job['paths'] or not all(isinstance(path,str) and path.strip() for path in job['paths']):return 2
            if not isinstance(job.get('target'),str) or not job['target'].strip():return 2
            from photo_export import export_photos
            from media_services import PHOTOS
            if not all(Path(path).is_file() and Path(path).suffix.lower() in PHOTOS for path in job['paths']):return 2
            result=export_photos(job['paths'],job['target'],job.get('format','jpeg'),job.get('quality',98),source_roots=job.get('source_roots'))
            return 0 if result.get('status')=='complete' and result.get('files',0)>0 and not result.get('failed_files') else 2
        except Exception:return 2
    if args.worker:
        from device_access import device_access
        with device_access():
            return asyncio.run(worker(args.destination,int(args.limit_gb*1e9),args.move,args.session_dir))
    from desktop import run
    return run(args)
if __name__=='__main__':sys.exit(main())
