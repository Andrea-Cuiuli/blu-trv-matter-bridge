# SPDX-License-Identifier: Apache-2.0
"""Exercise the mobile panel in Chromium with an in-memory Home Assistant connection."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

PANEL = (
    Path(__file__).resolve().parents[2] / "custom_components/blu_trv_bridge/panel.js"
)
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(
        executable_path=os.environ.get("CHROMIUM_PATH")
    )
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route(
        "http://manager.test/",
        lambda route: route.fulfill(content_type="text/html", body="<body></body>"),
    )
    page.goto("http://manager.test/")
    page.add_script_tag(path=PANEL)
    page.evaluate("""() => {
      const s = {key:'27/1', name:'Room sensor', ep:1, temperature:19.2, available:true};
      const r = {key:'29/11/one',name:'Radiator',mode:0,position:0,available:true,battery:37};
      const b = {key:'29',name:'My bridge',device:'abc',version:1,firmware:'0.1.0',available:true,radiators:[r]};
      const data = {bridges:[b],sensors:[s],areas:{bath:'Bathroom'}};
      const panel = document.createElement('blu-trv-bridge-panel'); window.panel=panel;
      let source = [];
      window.calls = [];
      panel.hass = {callWS:async ({action,key,data:args}) => {
        window.calls.push([action,key,args]);
        if(action==='snapshot') return structuredClone(data);
        if(action==='source') return source;
        if(action==='assign') {source=args.sensor?[args.sensor]:[];return {targets:source,cleanup_pending:false};}
        if(action==='name') Object.assign(r,{name:args.name,area:args.area});
        if(action==='check') return {version:2,name:'0.2.0'};
        if(action==='install') b.requested = {version:2,name:'0.2.0'};
      },fetchWithAuth:async()=>({ok:true})};
      window.discover=()=>{b.radiators.push({...r,key:'29/12/two',name:'New radiator',mode:4});return panel.refresh(true)};
      document.body.append(panel);
    }""")
    page.get_by_text("Heating controls", exact=True).click()
    page.get_by_label("Opening (%)").fill("20")
    page.get_by_role("button", name="Set opening").click()
    assert page.evaluate("calls.some(x=>x[0]==='position'&&x[2].value===20)")
    page.get_by_text("Regulator room sensor", exact=True).click()
    page.get_by_label("Temperature source").select_option("27/1")
    page.get_by_text("Apply source", exact=True).click()
    expect(page.get_by_text("Assigned: Room sensor", exact=False)).to_be_visible()
    page.get_by_label("Temperature source").select_option("")
    page.get_by_text("Apply source", exact=True).click()
    expect(page.get_by_text("Assigned: Internal sensor", exact=True)).to_be_visible()
    page.get_by_text("Name and room", exact=True).click()
    page.get_by_label("Name", exact=True).fill("Bath radiator")
    page.get_by_label("Room", exact=True).select_option("bath")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("heading", name="Bath radiator · Bathroom")).to_be_visible()
    page.get_by_role("button", name="Add a radiator").click()
    page.get_by_label("Control mode").select_option("4")
    expect(page.get_by_text("hold the running bridge", exact=False)).to_contain_text(
        "6 seconds"
    )
    page.evaluate("discover()")
    page.get_by_role("button", name="Name and assign room").click()
    expect(page.get_by_role("heading", name="New radiator")).to_be_visible()
    page.get_by_text("Bridge firmware", exact=True).click()
    page.get_by_label("S3 Matter image").set_input_files(
        {
            "name": "sample.ota",
            "mimeType": "application/octet-stream",
            "buffer": b"fixture",
        }
    )
    page.get_by_role("button", name="Import image").click()
    page.get_by_role("button", name="Check for update").click()
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.get_by_role("button", name="Install 0.2.0").click()
    assert not page.evaluate("calls.some(x=>x[0]==='install')")
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Install 0.2.0").click()
    assert page.evaluate("calls.some(x=>x[0]==='install'&&x[2].version===2)")
    assert page.evaluate("panel.scrollWidth<=390")
    assert not errors, errors
    browser.close()
    print(
        "Mobile Chromium enrollment, sensor selection/removal, naming, heating and update controls passed"
    )
