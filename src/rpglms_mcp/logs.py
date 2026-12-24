"""Keeps what a caller sent out of the log, even when a library's error quotes it."""

import logging
from pathlib import Path
from typing import TextIO


def _where(record: logging.LogRecord) -> str:
    """Where the error was raised. The line that logged it is often far away, in a library."""
    trace = record.exc_info[2] if record.exc_info else None
    if trace is None:
        return f"{record.module}:{record.lineno}"
    while trace.tb_next:
        trace = trace.tb_next
    return f"{Path(trace.tb_frame.f_code.co_filename).stem}:{trace.tb_lineno}"


def _without_content(record: logging.LogRecord) -> bool:
    """This server's own lines hold counts. A library's error can quote the request, so those keep
    only where it happened and the kind of error."""
    library = record.name.partition(".")[0]
    error = record.exc_info[0] if record.exc_info else None
    if library != "rpglms_mcp" and (error or library == "mcp"):
        kind = f" ({error.__name__})" if error else ""
        record.msg = f"a problem at {_where(record)}{kind}"
        record.args = None
        record.exc_info = record.exc_text = record.stack_info = None
    return True


def set_up_logs(stream: TextIO | None = None) -> None:
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    handler.addFilter(_without_content)
    # `force` takes the place of any handler set up earlier. That one wouldn't have the filter.
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for chatty in ("httpx2", "mcp"):
        logging.getLogger(chatty).setLevel(logging.WARNING)
