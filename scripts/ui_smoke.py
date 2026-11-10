"""Exercise the browser workflow against an isolated, disposable local database."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "test-results"
PDF = b"%PDF-1.4\n1 0 obj <</Type /Catalog>> endobj\n%%EOF\n"


def main():
    OUTPUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            **os.environ,
            "QMS_MODE": "demo",
            "QMS_ALLOW_RESET": "1",
            "RESET_ON_START": "0",
            "QMS_DB": str(Path(temporary) / "qms.sqlite"),
            "QMS_UPLOADS": str(Path(temporary) / "uploads"),
        }
        with (OUTPUT / "browser-server.log").open("w") as logs:
            server = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=ROOT,
                env=env,
                stdout=logs,
                stderr=logs,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            try:
                base = f"http://127.0.0.1:{port}"
                for _ in range(100):
                    try:
                        urllib.request.urlopen(base + "/api/health", timeout=1).close()
                        break
                    except OSError:
                        if server.poll() is not None:
                            raise RuntimeError(
                                "Server failed; inspect browser-server.log"
                            )
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Server did not start")
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(
                        headless=True, channel="msedge" if os.name == "nt" else None
                    )
                    page = browser.new_page(viewport={"width": 1440, "height": 1050})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(base)
                    expect(
                        page.get_by_role("heading", name="Quality dashboard")
                    ).to_be_visible()
                    # The visual overview must be connected to live demo state.
                    expect(page.locator(".quality-stage")).to_have_count(4)
                    expect(
                        page.get_by_role("heading", name="Handover readiness", exact=True)
                    ).to_be_visible()
                    expect(
                        page.get_by_role("heading", name="Technical monitoring")
                    ).to_be_visible()
                    expect(
                        page.locator('link[href="/dashboard-theme.css"]')
                    ).to_have_count(1)
                    page.screenshot(
                        path=OUTPUT / "dashboard-desktop.png", full_page=True
                    )
                    # A slow previous view must never overwrite the destination form.
                    page.evaluate("""async () => {
                        const original = window.fetch;
                        window.fetch = async (...args) => {
                            const response = await original(...args);
                            if (String(args[0]).includes('/api/dashboard'))
                                await new Promise(resolve => setTimeout(resolve, 400));
                            return response;
                        };
                        const pending = route();
                        location.hash = '#/elements';
                        await pending;
                        window.fetch = original;
                    }""")
                    expect(page.locator("#view")).to_have_attribute(
                        "data-route", "#/elements"
                    )
                    expect(
                        page.get_by_role("heading", name="Elements", exact=True)
                    ).to_be_visible()
                    for route, heading in [
                        ("elements", "Elements"),
                        ("requirements", "Requirements"),
                        ("registers", "Project setup"),
                        ("log", "Activity log"),
                        ("monitoring", "Field monitoring"),
                    ]:
                        page.goto(base + "/#/" + route)
                        expect(
                            page.get_by_role(
                                "heading", name=heading, exact=route != "requirements"
                            )
                        ).to_be_visible()
                    page.goto(base + "/#/device/demo-tsim-01")
                    expect(
                        page.get_by_role(
                            "heading", name="Demo battery test (fictitious)"
                        )
                    ).to_be_visible()
                    expect(page.locator(".chart svg")).to_be_visible()
                    # Task-focused dashboard and NCR filters.
                    page.goto(base + "/#/dashboard")
                    expect(page.get_by_role("heading", name="My actions")).to_be_visible()
                    page.goto(base + "/#/ncrs")
                    expect(page.locator("#ncr-count")).to_contain_text("records")
                    page.locator("#ncr-mine").check()
                    expect(page.locator("#ncr-count")).to_contain_text("records")
                    page.locator("#ncr-status").select_option("closed")
                    expect(page.locator("#ncr-count")).to_contain_text("0 of")
                    page.locator("#ncr-clear").click()
                    expect(page.locator("#ncr-query")).to_have_value("")
                    page.goto(base + "/#/registers")
                    expect(page.locator(".setup-jumps a")).to_have_count(5)
                    page.goto(base + "/#/element/3")
                    expect(
                        page.get_by_role(
                            "heading", name="Inspection and test plan", exact=False
                        )
                    ).to_be_visible()
                    page.screenshot(
                        path=OUTPUT / "hold-point-desktop.png", full_page=True
                    )
                    page.get_by_role("button", name="Record inspection").first.click()
                    expect(page.get_by_role("button", name="Save inspection")).to_be_disabled()
                    page.get_by_role("button", name="Fail", exact=True).click()
                    page.locator('textarea[id^="n-"]').fill(
                        "Pile toe above approved level; area isolated"
                    )
                    page.get_by_role("button", name="Save inspection").click()
                    expect(
                        page.get_by_role("button", name="Record containment")
                    ).to_be_visible()
                    page.locator("#f-containment").fill(
                        "Area isolated and no further work permitted"
                    )
                    page.get_by_role("button", name="Record containment").click()
                    page.locator('.who button[data-user="engineer"]').click()
                    expect(page.locator("#f-disposition")).to_be_visible()
                    page.locator("#f-disposition").select_option("rework")
                    page.locator("#f-disposition_note").fill("Reinstall per drawing")
                    page.locator("#f-release_conditions").fill(
                        "Confirm pile toe and document measurements"
                    )
                    page.get_by_role("button", name="Approve disposition").click()
                    page.locator('.who button[data-user="quality"]').click()
                    expect(page.locator("#f-correction")).to_be_visible()
                    for field, text in [
                        ("correction", "Pile reinstalled"),
                        ("root_cause", "Incorrect setup"),
                        (
                            "corrective_action",
                            "Independent setup check before installation",
                        ),
                    ]:
                        page.locator("#f-" + field).fill(text)
                    page.locator("#f-root_cause_cat").select_option("Procedure")
                    page.locator("#ncr-evidence").set_input_files(
                        {
                            "name": "correction.pdf",
                            "mimeType": "application/pdf",
                            "buffer": PDF,
                        }
                    )
                    page.get_by_role("button", name="Record action", exact=True).click()
                    expect(
                        page.get_by_role("button", name="Verify and close")
                    ).to_be_visible()
                    ncr_url = page.url
                    page.screenshot(
                        path=OUTPUT / "ncr-workflow-desktop.png", full_page=True
                    )
                    page.goto(base + "/#/element/3")
                    page.get_by_role("button", name="Re-inspect", exact=True).click()
                    page.get_by_role("button", name="Pass", exact=True).click()
                    page.locator('textarea[id^="n-"]').fill(
                        "Toe level confirmed by survey"
                    )
                    page.locator('input[id^="ev-"]').set_input_files(
                        {
                            "name": "survey.pdf",
                            "mimeType": "application/pdf",
                            "buffer": PDF,
                        }
                    )
                    with page.expect_response(
                        lambda response: response.url.endswith("/api/inspections")
                        and response.request.method == "POST"
                    ) as saved:
                        page.get_by_role("button", name="Save inspection").click()
                    assert saved.value.status == 200
                    expect(page.locator("#view")).to_have_attribute(
                        "data-route", "#/element/3"
                    )
                    expect(
                        page.get_by_role("button", name="Re-inspect", exact=True)
                    ).to_have_count(0)
                    page.goto(ncr_url)
                    expect(page.locator("#view")).to_have_attribute(
                        "data-route", "#" + ncr_url.split("#", 1)[1]
                    )
                    page.locator("#f-verification").fill(
                        "Follow-up survey and subsequent pile checks confirm effectiveness"
                    )
                    page.locator("#ncr-evidence").set_input_files(
                        {
                            "name": "verification.pdf",
                            "mimeType": "application/pdf",
                            "buffer": PDF,
                        }
                    )
                    page.get_by_role("button", name="Verify and close").click()
                    expect(
                        page.get_by_text(
                            "Correction done, cause addressed and effectiveness verified."
                        )
                    ).to_be_visible()
                    page.goto(base + "/#/rig")
                    expect(page.locator("#kcup")).to_be_disabled()
                    page.locator("#kcfile").set_input_files({
                        "name": "invalid.csv",
                        "mimeType": "text/csv",
                        "buffer": b"wrong,columns\n1,2\n",
                    })
                    expect(page.locator("#kcfile + p")).to_contain_text(
                        "header mismatch"
                    )
                    expect(page.locator("#kcup")).to_be_disabled()
                    page.get_by_role(
                        "button", name="Import sample export (30 columns)"
                    ).click()
                    expect(page.locator("#kcres")).to_contain_text(
                        "30 columns imported"
                    )
                    expect(page.locator("#kcres")).to_contain_text("3 out of tolerance")
                    page.screenshot(path=OUTPUT / "rig-desktop.png", full_page=True)
                    page.goto(base + "/#/req/2")
                    expect(
                        page.get_by_role(
                            "heading", name="R-002 Concrete cover, foundations"
                        )
                    ).to_be_visible()
                    page.screenshot(
                        path=OUTPUT / "traceability-desktop.png", full_page=True
                    )
                    page.goto(base + "/#/log")
                    page.get_by_role("button", name="Verify audit chain").click()
                    expect(page.locator("#audit-result")).to_contain_text(
                        "events verified"
                    )
                    expect(page.locator("#toast")).to_be_hidden(timeout=10000)
                    page.set_viewport_size({"width": 390, "height": 844})
                    page.goto(base + "/#/dashboard")
                    menu = page.locator("#mobile-menu-toggle")
                    expect(menu).to_be_visible()
                    expect(page.locator("#main-nav")).to_be_hidden()
                    menu.click()
                    expect(page.locator("#main-nav")).to_be_visible()
                    expect(menu).to_have_attribute("aria-expanded", "true")
                    page.locator('#main-nav a[data-nav="ncrs"]').click()
                    expect(page.locator("#main-nav")).to_be_hidden()
                    expect(page.locator(".ncr-cards")).to_be_visible()
                    for route in [
                        "dashboard",
                        "elements",
                        "ncrs",
                        "requirements",
                        "rig",
                        "registers",
                        "monitoring",
                        "device/demo-tsim-01",
                    ]:
                        page.goto(base + "/#/" + route)
                        expect(page.locator("#view h1")).to_be_visible()
                        page.wait_for_timeout(100)
                        assert page.evaluate(
                            "document.documentElement.scrollWidth <= innerWidth"
                        ), f"Horizontal page overflow: {route}"
                        if route in {"dashboard", "rig"}:
                            page.screenshot(
                                path=OUTPUT / f"{route}-mobile.png", full_page=True
                            )
                    assert not errors, errors
                    browser.close()
                print(
                    "Browser workflow passed: NCR lifecycle, evidence, rig import, audit, monitoring, desktop and eight mobile routes."
                )
            finally:
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    main()
