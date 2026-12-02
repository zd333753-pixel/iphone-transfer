"""A shared device-operation mutex; no file, media list or activity journal."""
from contextlib import contextmanager
from functools import wraps
import win32api
import win32event
from media_services import _check

@contextmanager
def device_access(cancel=None):
    handle=win32event.CreateMutex(None,False,r'Local\iPhoneTransferDeviceAccess-v2');owned=False
    try:
        while True:
            _check(cancel);result=win32event.WaitForSingleObject(handle,100)
            if result in (win32event.WAIT_OBJECT_0,win32event.WAIT_ABANDONED):owned=True;break
            if result!=win32event.WAIT_TIMEOUT:raise OSError('Device mutex unavailable')
        yield
    finally:
        if owned:win32event.ReleaseMutex(handle)
        win32api.CloseHandle(handle)

def serialized_device(function):
    @wraps(function)
    async def wrapped(*args,**kwargs):
        with device_access():return await function(*args,**kwargs)
    return wrapped
