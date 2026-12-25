"""Redaction and the Secret wrapper: a secret cannot reach a log line however a message is built."""

from __future__ import annotations

import io
import logging
import pickle

import pytest

from installer.log import LOGGER_NAME, REDACTED, configure_logging, redact, register_secret, unregister_secret
from installer.secret import Secret

VALUE = "s3cr3t-value-0123456789abcdef"


def test_a_registered_secret_is_masked_wherever_it_appears() -> None:
    register_secret(VALUE)
    assert redact(f"a {VALUE} b {VALUE}") == f"a {REDACTED} b {REDACTED}"


def test_a_secret_that_is_too_short_to_mask_safely_is_refused() -> None:
    with pytest.raises(ValueError, match="at least"):
        register_secret("short")


def test_a_secret_containing_another_is_masked_whole() -> None:
    register_secret("abcdefgh")
    register_secret("abcdefghijklmnop")
    assert redact("x abcdefghijklmnop y") == f"x {REDACTED} y"


@pytest.mark.parametrize(
    "text", ["passphrase=hunter2hunter2", "Passphrase: 'two words here'", "recovery_key = AAAA-BBBB", "token: abc"]
)
def test_credential_pairs_are_masked_even_when_never_registered(text: str) -> None:
    assert REDACTED in redact(text)


def test_log_lines_are_redacted_including_args_and_exceptions(log_buffer: io.StringIO) -> None:
    register_secret(VALUE)
    logger = logging.getLogger(f"{LOGGER_NAME}.test")
    logger.info("value %s", VALUE)
    try:
        raise RuntimeError(f"failed with {VALUE}")
    except RuntimeError:
        logger.exception("boom")
    assert VALUE not in log_buffer.getvalue()
    assert REDACTED in log_buffer.getvalue()


def test_configure_logging_is_repeatable() -> None:
    configure_logging(io.StringIO())
    configure_logging(io.StringIO())
    assert len(logging.getLogger(LOGGER_NAME).handlers) == 1


def test_a_secret_never_prints_or_pickles() -> None:
    secret = Secret(VALUE)
    for text in (str(secret), repr(secret), f"{secret}", f"{secret!r}", "%s" % secret, "{}".format(secret)):  # noqa: UP031, UP032
        assert VALUE not in text
    with pytest.raises(TypeError):
        pickle.dumps(secret)
    assert secret.reveal() == VALUE and secret.reveal_bytes() == VALUE.encode()


def test_a_record_that_cannot_be_scrubbed_is_replaced_never_written_raw(log_buffer: io.StringIO) -> None:
    logging.getLogger(f"{LOGGER_NAME}.test").info("value %d", VALUE)  # the wrong format: rendering it fails
    assert VALUE not in log_buffer.getvalue()
    assert "log record suppressed: redaction failed" in log_buffer.getvalue()


def test_a_secret_that_is_taken_out_again_is_no_longer_masked_and_the_others_still_are() -> None:
    register_secret(VALUE)
    register_secret("another-secret-value")
    unregister_secret(VALUE)
    unregister_secret("never registered")
    assert redact(f"{VALUE} another-secret-value") == f"{VALUE} {REDACTED}"


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ('passphrase="with a \\" quote inside" rest', "rest"),
        ("secret='with a \\' quote inside' rest", "rest"),
        ('password="cut off in the middle\nnext line', "next line"),
    ],
)
def test_a_quoted_value_is_masked_whole_even_with_quotes_in_it_or_cut_off(text: str, left: str) -> None:
    masked = redact(text)
    assert "quote inside" not in masked and "in the middle" not in masked and masked.endswith(left)
