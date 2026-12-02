from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from config import PROJECT_ROOT, RESUME_PATH

if TYPE_CHECKING:
    from playwright.sync_api import Page

AIA_WORKDAY_HOST = "aia.wd3.myworkdayjobs.com"
AIA_WORKDAY_BOARD_URL = f"https://{AIA_WORKDAY_HOST}/External"
BROWSER_PROFILE_DIR = PROJECT_ROOT / ".browser_profiles" / "aia-workday"


class ManualActionRequired(RuntimeError):
    pass


class SubmissionOutcomeUnknown(RuntimeError):
    pass


class AiaWorkdayApplicationAgent:
    def submit(self, job_url: str, cover_letter: str) -> None:
        parsed_url = urlsplit(job_url)
        if parsed_url.scheme != "https" or parsed_url.hostname != AIA_WORKDAY_HOST:
            raise ManualActionRequired(
                "Only public AIA Workday job URLs can be submitted automatically."
            )
        if not RESUME_PATH.is_file():
            raise ManualActionRequired(f"Resume file not found: {RESUME_PATH}")
        if not cover_letter.strip():
            raise ManualActionRequired(
                "A cover letter is missing. Review and generate it before submission."
            )
        if not BROWSER_PROFILE_DIR.is_dir():
            raise ManualActionRequired(
                "AIA Workday is not signed in. Run "
                "`python -m agents.aia_workday_application --login`, sign in, "
                "then close the browser and retry."
            )

        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            raise RuntimeError(
                "Browser automation is unavailable. Install requirements and run "
                "`python -m playwright install chromium`."
            ) from error

        submission_attempted = False
        resume_uploaded = False
        cover_letter_used = False
        try:
            with sync_playwright() as playwright:
                context = playwright.chromium.launch_persistent_context(
                    user_data_dir=str(BROWSER_PROFILE_DIR),
                    headless=False,
                )
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.goto(job_url, wait_until="domcontentloaded", timeout=45_000)
                    self._check_for_manual_intervention(page)
                    self._click_first_visible(
                        page,
                        ("button", "link"),
                        re.compile(r"^apply(?: now)?$", re.IGNORECASE),
                    )

                    for _ in range(12):
                        page.wait_for_load_state("domcontentloaded", timeout=15_000)
                        self._check_for_manual_intervention(page)
                        resume_uploaded = self._upload_resume(page) or resume_uploaded
                        cover_letter_used = (
                            self._fill_cover_letter(page, cover_letter) or cover_letter_used
                        )

                        missing_fields = self._missing_required_fields(page)
                        if missing_fields:
                            fields = ", ".join(missing_fields[:8])
                            raise ManualActionRequired(
                                "AIA Workday requires answers the agent cannot safely "
                                f"infer: {fields}. Complete these in your Workday "
                                "profile, or complete the application manually."
                            )

                        submit_button = page.get_by_role(
                            "button",
                            name=re.compile(r"^submit(?: application)?$", re.IGNORECASE),
                        )
                        if submit_button.count() and submit_button.first.is_visible():
                            if not resume_uploaded:
                                raise ManualActionRequired(
                                    "The resume was not attached to the AIA Workday "
                                    "application. Complete this step manually."
                                )
                            if not cover_letter_used:
                                raise ManualActionRequired(
                                    "AIA Workday has no supported cover-letter field on "
                                    "this application. Add the reviewed letter manually."
                                )
                            submission_attempted = True
                            submit_button.first.click()
                            try:
                                page.get_by_text(
                                    re.compile(
                                        r"application (?:has been )?submitted|"
                                        r"thank you for applying|successfully submitted",
                                        re.IGNORECASE,
                                    )
                                ).wait_for(timeout=20_000)
                            except PlaywrightTimeoutError as error:
                                raise SubmissionOutcomeUnknown(
                                    "AIA Workday did not show a submission confirmation."
                                ) from error
                            return

                        continue_button = page.get_by_role(
                            "button",
                            name=re.compile(
                                r"^(?:save and )?continue|next$",
                                re.IGNORECASE,
                            ),
                        )
                        if not continue_button.count() or not continue_button.first.is_visible():
                            raise ManualActionRequired(
                                "AIA Workday is showing an unsupported application step. "
                                "Open the job posting and complete the application manually."
                            )
                        continue_button.first.click()

                    raise ManualActionRequired(
                        "AIA Workday application exceeded the supported number of steps. "
                        "Open the job posting and complete the application manually."
                    )
                finally:
                    context.close()
        except SubmissionOutcomeUnknown:
            raise
        except ManualActionRequired:
            raise
        except (PlaywrightError, OSError) as error:
            if submission_attempted:
                raise SubmissionOutcomeUnknown(
                    "The browser lost the response after clicking Submit."
                ) from error
            raise RuntimeError(
                f"AIA Workday browser submission failed: {error}"
            ) from error

    @staticmethod
    def _click_first_visible(
        page: Page,
        roles: tuple[str, ...],
        name_pattern: re.Pattern[str],
    ) -> None:
        for role in roles:
            matches = page.get_by_role(role, name=name_pattern)
            for index in range(matches.count()):
                candidate = matches.nth(index)
                if candidate.is_visible():
                    candidate.click()
                    return

    @staticmethod
    def _check_for_manual_intervention(page: Page) -> None:
        current_url = page.url.lower()
        body = page.locator("body").inner_text(timeout=10_000).lower()
        if "/login" in current_url or "sign in to your account" in body:
            raise ManualActionRequired(
                "AIA Workday requires sign-in. Run "
                "`python -m agents.aia_workday_application --login`, sign in, "
                "close the browser and retry."
            )
        if re.search(
            r"captcha|verify you are human|prove you are not a robot|security check",
            body,
        ):
            raise ManualActionRequired(
                "AIA Workday requires human verification. Complete it manually; "
                "the agent will not bypass it."
            )

    @staticmethod
    def _upload_resume(page: Page) -> bool:
        file_inputs = page.locator('input[type="file"]')
        for index in range(file_inputs.count()):
            file_input = file_inputs.nth(index)
            label = file_input.evaluate(
                "(element) => [element.getAttribute('aria-label'), "
                "element.labels?.[0]?.innerText, "
                "element.parentElement?.innerText].filter(Boolean).join(' ')"
            )
            if re.search(r"resume|curriculum vitae|\bcv\b", label, re.IGNORECASE):
                file_input.set_input_files(str(RESUME_PATH))
                return True
        return False

    @staticmethod
    def _fill_cover_letter(page: Page, cover_letter: str) -> bool:
        fields = page.get_by_label(re.compile(r"cover letter", re.IGNORECASE))
        used = False
        for index in range(fields.count()):
            field = fields.nth(index)
            if field.is_visible() and field.is_enabled():
                field.fill(cover_letter)
                used = True
        return used

    @staticmethod
    def _missing_required_fields(page: Page) -> list[str]:
        required_fields = page.locator(
            "input[required], textarea[required], select[required], "
            "input[aria-required='true'], textarea[aria-required='true'], "
            "select[aria-required='true'], [role='textbox'][aria-required='true'], "
            "[role='combobox'][aria-required='true']"
        )
        missing = []
        for index in range(required_fields.count()):
            field = required_fields.nth(index)
            if not field.is_visible() or not field.is_enabled():
                continue
            details = field.evaluate(
                "(element) => ({"
                "label: element.getAttribute('aria-label') || "
                "element.labels?.[0]?.innerText || element.name || 'required field',"
                "value: element.value || element.getAttribute('aria-valuetext') || '',"
                "type: element.type || '',"
                "checked: Boolean(element.checked),"
                "radioGroupChecked: element.type === 'radio' && "
                "Array.from(document.querySelectorAll('input[type=\"radio\"]'))"
                ".some((candidate) => candidate.name === element.name && candidate.checked)"
                "})"
            )
            if details["type"] == "radio":
                if not details["radioGroupChecked"]:
                    missing.append(details["label"].strip())
            elif details["type"] == "checkbox":
                if not details["checked"]:
                    missing.append(details["label"].strip())
            elif not details["value"].strip():
                missing.append(details["label"].strip())
        return missing


def open_login_browser() -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError(
            "Install requirements and run `python -m playwright install chromium`."
        ) from error

    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(BROWSER_PROFILE_DIR),
            headless=False,
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(AIA_WORKDAY_BOARD_URL, wait_until="domcontentloaded")
        print("Sign in to AIA Workday, then close the browser window.")
        try:
            while any(not opened_page.is_closed() for opened_page in context.pages):
                time.sleep(1)
        finally:
            context.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--login", action="store_true")
    arguments = parser.parse_args()
    if not arguments.login:
        parser.error("Use --login to open the local AIA Workday sign-in browser.")
    open_login_browser()
