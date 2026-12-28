"""The primary owns byte zero. Byte one is status only, never authority to send."""
import os
import threading


def acquire(fd,wait):
    if os.name=="nt":
        import msvcrt
        fd.seek(0)
        msvcrt.locking(fd.fileno(),msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK,1)
    else:
        import fcntl
        fcntl.flock(fd,fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


def release(fd):
    if os.name=="nt":
        import msvcrt
        fd.seek(0)
        msvcrt.locking(fd.fileno(),msvcrt.LK_UNLCK,1)
    else:
        import fcntl
        fcntl.flock(fd,fcntl.LOCK_UN)


def open_lock(path):
    path.touch(mode=0o600,exist_ok=True)
    return path.open("r+b",buffering=0)


class SharedLock:
    """Reentrant in one thread, exclusive across independent web processes."""
    def __init__(self,path):
        self.fd=open_lock(path)
        self.local=threading.RLock()
        self.depth=0

    def __enter__(self):
        self.local.acquire()
        try:
            if not self.depth:
                acquire(self.fd,True)
            self.depth+=1
            return self
        except BaseException:
            self.local.release()
            raise

    def __exit__(self,*args):
        try:
            self.depth-=1
            if not self.depth:
                release(self.fd)
        finally:
            self.local.release()


class Owner:
    def __init__(self,path):
        self.fd=open_lock(path)
        self.mutex=threading.Lock()
        try:
            acquire(self.fd,False)
            self.set(False)
        except BaseException:
            self.fd.close()
            raise

    def set(self,live):
        with self.mutex:
            self.fd.seek(1)
            self.fd.write(b"1" if live else b"0")


def owner_status(path):
    with path.open("r+b",buffering=0) as fd:
        try:
            acquire(fd,False)
        except (PermissionError,BlockingIOError):
            fd.seek(1)
            return True,fd.read(1)==b"1"
        return False,False


def owner_live(path):
    return owner_status(path)[1]
