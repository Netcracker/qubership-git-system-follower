# Copyright 2024-2025 NetCracker Technology Corporation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from typing import Callable
import functools


class NeedRetry(Exception):
    def __init__(self, msg='', *args):
        super().__init__(msg, *args)


class MaxRetries(Exception):
    def __init__(self, msg, *args):
        super().__init__(msg, *args)


def retry(max_retries: int = 5, *, output_func: Callable = print, error_output_func: Callable = print):
    """ Decorator to re-execute the function if an exception occurs

    :param max_retries: Maximum number of attempts to execute the function
    :param output_func: normal message output function
    :param error_output_func: error output function
    """
    def decorator_retry(func):
        @functools.wraps(func)
        def wrapper_retry(*args, **kwargs):
            count = 0
            while count < max_retries:
                try:
                    result = func(*args, **kwargs)
                    return result
                except NeedRetry as error:
                    count += 1
                    error_output_func(f'{error.__class__.__name__}: {error}')

                if count >= max_retries:
                    raise MaxRetries('Max retries reached. Operation failed')
                output_func(f'There is been an error. Retry №{count}')
        return wrapper_retry
    return decorator_retry


def wait_until(
    check_fn: Callable[[], bool],
    *,
    poll_interval: int = 5,
    max_wait: int = 30,
    error_msg: str = '',
    success_msg: str | None = None,
    sleep_fn: Callable[[int], None] | None = None,
    on_retry: Callable[[int, int], None] | None = None,
) -> bool:
    """Wait until check_fn returns True or max_wait is exceeded.

    Polls check_fn every poll_interval seconds, including a final check at the
    max_wait boundary (30s / 5s -> 7 checks: t=0, 5, ..., 30).
    Useful for waiting for resources to become available (branches, tags, pipelines, etc.).

    :param check_fn: Callable that returns True when the desired condition is met.
                     If it raises an exception, the exception is caught and retry continues.
    :param poll_interval: Seconds between each poll (default: 5, matches BRANCH_POLL_WAIT)
    :param max_wait: Maximum total seconds to wait (default: 30, matches BRANCH_MAX_WAIT)
    :param error_msg: Message to log when max_wait is exceeded (optional)
    :param success_msg: Message to log when condition is met (optional)
    :param sleep_fn: Function to sleep for poll_interval seconds. If None, uses time.sleep.
                     Pass time.sleep or a mock for testing.
    :param on_retry: Optional callback ``(attempt, elapsed_seconds)`` invoked before each
                     wait. When omitted, a generic message is printed.
    :return: True if check_fn returned True within max_wait, False if max_wait exceeded
    """
    import time as _time

    if sleep_fn is None:
        sleep_fn = _time.sleep

    total = 0
    attempt = 0

    while True:
        attempt += 1
        try:
            result = check_fn()
            if result:
                if success_msg:
                    print(success_msg)
                return True
        except Exception:
            # If check_fn raises, we retry (same behavior as _wait_for_branch)
            pass

        # A failed check at the exact max_wait boundary still counts as an
        # attempt, matching the original _wait_for_branch loop (30s / 5s -> 7
        # checks). The sleep is what would push us over budget.
        if total >= max_wait:
            break

        if on_retry is not None:
            on_retry(attempt, total)
        else:
            if attempt == 1:
                print(
                    f'Waiting for condition (max {max_wait}s, polling every {poll_interval}s)...'
                )
            print(
                f'Condition not met yet (attempt {attempt}, elapsed {total}s)... '
            )

        sleep_fn(poll_interval)
        total += poll_interval

    if error_msg:
        print(error_msg)
    return False
