"""Local packet contract. No remote transport or vendor authentication."""
from contextlib import contextmanager
import re


class SubmissionRejected(ValueError):
    pass


@contextmanager
def capture_manual_request():
    yield {}


def packet(device, style, digits):
    if not re.fullmatch("[0-9]{1,20}",device) or not re.fullmatch("0|[1-9][0-9]{0,9}",digits) or not style.fits(digits):
        raise ValueError("invalid display")
    return "render", {"target":device,"value":digits,"layout":style.model_dump()}
