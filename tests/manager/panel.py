# SPDX-License-Identifier: Apache-2.0
"""Exercise the mobile panel in Chromium with an in-memory Home Assistant connection."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

PANEL = (
    Path(__file__).resolve().parents[2] / "custom_components/blu_trv_bridge/panel.js"
)
version = json.loads(PANEL.with_name("manifest.json").read_text())["version"].replace(
    ".", "-"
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
    # A running HA tab can already have the original panel registered.
    page.evaluate("""() => {
      customElements.define('blu-trv-bridge-panel', class extends HTMLElement {});
    }""")
    module_url = f"http://manager.test/blu_trv_bridge_assets/panel.js?v={version}"
    page.route(
        module_url,
        lambda route: route.fulfill(content_type="text/javascript", path=PANEL),
    )
    page.add_script_tag(type="module", url=module_url)
    page.evaluate(
        """(panelName) => {
      const s = {key:'27/1', name:'Room sensor', ep:1, temperature:19.2, available:true};
      const r = {key:'29/11/one',device:'trv-id',name:'TRV',mode:0,position:0,available:true,valve_only_ready:true,battery:37,maintenance:true,rssi:-64,calibrated:true,calibration_request:0};
      Object.assign(r,{staging_phase:"ready",staged_build:"20261118-081429/v1.5.2@1cf4e423"});
      const b = {key:'29',name:'My bridge',device:'abc',version:3,pairing_modes:['valve_only','regulated'],firmware:'0.1.0',available:true,radiators:[r]};
      const data = {bridges:[b],sensors:[s],areas:{bath:'Bathroom'}};
      const panel = document.createElement(panelName); window.panel=panel;
      let source = [];
      window.calls = [];
      panel.hass = {callWS:async ({action,key,data:args}) => {
        window.calls.push([action,key,args]);
        if(action==='snapshot') return structuredClone(data);
        if(action==='source') return source;
        if(action==='assign') {source=args.sensor?[args.sensor]:[];return {targets:source,cleanup_pending:false};}
        if(action==='releases') return {build:'20261118-081429/v1.5.2@1cf4e423',published:'1.5.2',verified_digest:'ab'.repeat(32)};
        if(action==='name') Object.assign(r,args);
        if(action==='shelly_connect') Object.assign(r,{shelly_port:30200,shelly_device:"stock-shelly-device",shelly_name:"TRV (Shelly compatibility)"});
        if(action==='shelly_disconnect') Object.assign(r,{shelly_port:null,shelly_device:null,shelly_name:null});
        if(action==='check') return {version:2,name:'0.2.0'};
        if(action==='install') b.requested = {version:2,name:'0.2.0'};
        if(action==='s3_update_status') return {build:b.version,state:1,possible:b.ready,progress:null,history:"available",events:[
          {number:"42",type:0,previousState:4,newState:1,reason:2,targetSoftwareVersion:null},
          {number:"43",type:2,softwareVersion:13,bytesDownloaded:0,progressPercent:null,platformCode:null}]};
      },fetchWithAuth:async()=>({ok:true})};
      window.showExisting=yes=>{b.radiators=yes?[r]:[];return panel.refresh(true);};
      window.bootStatus=(build,ready)=>{b.version=build;b.ready=ready;return panel.refresh(true);};
      window.linkStatus=up=>{Object.assign(r,{available:up,staging_phase:up?"ready":"dns_no_nat64",ble_poll:{step:"security",result:23,age:10}});return panel.refresh(true);};
      window.receipt=(stage,target=0,result=stage==="verified"?0:12,position=0)=>{Object.assign(r,{position,position_receipt:{stage,target,result},valve_settings:{minimum:12,boost:false,override:null}});return panel.refresh(true);};
      window.identify=yes=>{r.identified=yes;r.key=yes?'29/11/one':'29/11/';return panel.refresh(true);};
      window.discover=()=>{b.radiators.push({...r,key:'29/12/two',name:'New TRV',mode:4});return panel.refresh(true)};
      document.body.append(panel);
    }""",
        f"blu-trv-bridge-panel-{version}",
    )
    page.evaluate("showExisting(false)")
    expect(
        page.get_by_text("No enrolled TRVs are visible.", exact=False)
    ).to_be_visible()
    page.get_by_role("button", name="Refresh TRVs", exact=True).click()
    assert page.evaluate(
        "calls.some(x=>x[0]==='interview'&&x[1]==='29')&&!calls.some(x=>x[0]==='pair')"
    )
    page.evaluate("showExisting(true)")
    page.evaluate("identify(false)")
    expect(
        page.get_by_text("Update the bridge S3 to 0.3.1", exact=False)
    ).to_be_visible()
    page.get_by_text("Shelly compatibility", exact=True).click()
    expect(
        page.get_by_text("A confirmed Matter enrollment identity", exact=False)
    ).to_be_visible()
    expect(
        page.get_by_role("button", name="Connect to Shelly integration")
    ).to_have_count(0)
    expect(page.get_by_text("Heating controls", exact=True)).to_have_count(0)
    page.evaluate("identify(true)")
    page.evaluate("() => {panel.remove(); document.body.append(panel)}")
    expect(page.get_by_role("heading", name="TRV", exact=True)).to_be_visible()
    expect(
        page.get_by_role("link", name="Open bridge device", exact=True)
    ).to_have_attribute("href", "/config/devices/device/abc")
    expect(
        page.get_by_role("link", name="Open TRV device", exact=True)
    ).to_have_attribute("href", "/config/devices/device/trv-id")
    expect(page.get_by_text("-64 dBm", exact=True)).to_be_visible()
    expect(page.get_by_text("Calibrated", exact=True)).to_be_visible()
    page.evaluate("linkStatus(false)")
    expect(page.get_by_text("Last TRV Bluetooth poll", exact=True)).to_be_visible()
    expect(
        page.get_by_text("Securing the bonded link · failed (code 23) · 10 s ago")
    ).to_be_visible()
    expect(
        page.get_by_text("Lookup failed · no NAT64 route advertised on Thread")
    ).to_be_visible()
    page.evaluate("linkStatus(true)")
    expect(page.get_by_text("Last TRV Bluetooth poll", exact=True)).to_have_count(0)
    page.evaluate("receipt('delayed readback')")
    expect(
        page.get_by_text("0% · Failed at delayed readback (code 12)")
    ).to_be_visible()
    expect(page.get_by_text("Minimum opening", exact=True)).to_be_visible()
    page.evaluate("receipt('write acknowledgement',100,7,100)")
    expect(
        page.get_by_text("100% · Bluetooth disconnected before acknowledgement (code 7) · Current reading matches")
    ).to_be_visible()
    page.evaluate("receipt('write acknowledgement',0,7,null)")
    expect(page.get_by_text("Current opening unknown", exact=False)).to_be_visible()
    page.evaluate("receipt('write acknowledgement',0,7,12)")
    expect(page.get_by_text("Now reporting 12%", exact=False)).to_be_visible()
    page.evaluate("receipt('delayed readback',0,7,0)")
    expect(
        page.get_by_text("0% · Bluetooth disconnected during delayed readback (code 7) · Current reading matches")
    ).to_be_visible()
    page.evaluate("receipt('write submission',0,7,0)")
    expect(page.get_by_text("0% · Failed at write submission (code 7)")).to_be_visible()
    page.evaluate("receipt('verified')")
    expect(page.get_by_text("0% · Confirmed on delayed read")).to_be_visible()
    page.locator("summary").filter(has_text="TRV firmware").click()
    page.get_by_role("button", name="Check TRV firmware").click()
    expect(page.get_by_text("Shelly’s current TRV build", exact=False)).to_contain_text(
        "20261118-081429/v1.5.2@1cf4e423"
    )
    expect(
        page.get_by_text("Staged image verified against Shelly", exact=False)
    ).to_contain_text("ab" * 32)
    expect(
        page.get_by_role("link", name="Open Home Assistant updates")
    ).to_have_attribute("href", "/config/updates")
    page.get_by_text("TRV maintenance", exact=True).click()
    trigger = page.get_by_role("button", name="Calibrate TRV", exact=True)
    page.once("dialog", lambda dialog: dialog.dismiss())
    trigger.click()
    assert not page.evaluate("calls.some(x=>x[0]==='calibrate')")
    page.once("dialog", lambda dialog: dialog.accept())
    trigger.click()
    assert page.evaluate(
        "calls.filter(x=>x[0]==='calibrate'&&x[1]==='29/11/one').length===1"
    )
    page.get_by_label("Automatic temperature control").select_option("4")
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Apply control mode").click()
    assert page.evaluate("calls.some(x=>x[0]==='regulator'&&x[2].enable===true)")
    page.get_by_text("Heating controls", exact=True).click()
    page.get_by_label("Opening (%)").fill("20")
    page.get_by_role("button", name="Set opening").click()
    assert page.evaluate("calls.some(x=>x[0]==='position'&&x[2].value===20)")
    page.get_by_text("Shelly compatibility", exact=True).click()
    page.get_by_role("button", name="Connect to Shelly integration").click()
    expect(page.get_by_role("link", name="Open Shelly TRV device")).to_have_attribute(
        "href", "/config/devices/device/stock-shelly-device"
    )
    page.get_by_text("Device names and room", exact=True).click()
    compatible = page.get_by_label("Shelly-compatible TRV name", exact=True)
    expect(compatible).to_have_value("TRV (Shelly compatibility)")
    compatible.fill("Bathroom heating")
    page.get_by_role("button", name="Save changes").click()
    expect(compatible).to_have_value("Bathroom heating")
    expect(page.get_by_label("Matter TRV name")).to_have_value("TRV")
    assert (
        page.evaluate("JSON.stringify(calls.filter(x=>x[0]==='name').at(-1)[2])")
        == '{"shelly_name":"Bathroom heating"}'
    )
    page.get_by_role("button", name="Stop Shelly compatibility").click()
    expect(compatible).to_have_count(0)
    expect(
        page.get_by_role("button", name="Connect to Shelly integration")
    ).to_be_visible()
    page.get_by_text("Regulator room sensor", exact=True).click()
    page.get_by_label("Temperature source").select_option("27/1")
    page.get_by_text("Apply source", exact=True).click()
    expect(page.get_by_text("Assigned: Room sensor", exact=False)).to_be_visible()
    page.get_by_label("Temperature source").select_option("")
    page.get_by_text("Apply source", exact=True).click()
    expect(page.get_by_text("Assigned: Internal sensor", exact=True)).to_be_visible()
    page.get_by_label("Matter TRV name").fill("Bath TRV")
    page.get_by_label("Matter TRV room").select_option("bath")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_role("heading", name="Bath TRV · Bathroom")).to_be_visible()
    page.get_by_role("button", name="Add a TRV", exact=True).click()
    page.get_by_label("Control mode").select_option("4")
    page.get_by_role("button", name="Start pairing").click()
    assert page.evaluate(
        "calls.filter(x=>x[0]==='pair'&&x[1]==='29'&&x[2].mode==='regulated').length===1"
    )
    expect(page.get_by_role("button", name="Start pairing")).to_be_disabled()
    page.evaluate("discover()")
    page.get_by_role("button", name="Name and assign room").click()
    expect(page.get_by_role("heading", name="New TRV")).to_be_visible()
    page.evaluate("bootStatus(12,true)")
    page.get_by_text("Bridge firmware", exact=True).click()
    page.get_by_role("button", name="Read S3 update status").click()
    expect(page.get_by_text("Running build 12 · Idle", exact=False)).to_be_visible()
    expect(
        page.get_by_text("#43 · Download error · build 13 · 0 bytes received")
    ).to_be_visible()
    expect(page.get_by_text("#42 · Downloading → Idle · Failure")).to_be_visible()
    expect(page.get_by_text("S3 ready for another update", exact=False)).to_have_count(
        0
    )
    page.evaluate("bootStatus(14,false)")
    page.get_by_role("button", name="Read S3 update status").click()
    expect(
        page.get_by_text("S3 reports updates are unavailable", exact=False)
    ).to_be_visible()
    page.evaluate("bootStatus(14,true)")
    page.get_by_role("button", name="Read S3 update status").click()
    expect(page.get_by_text("S3 ready for another update", exact=False)).to_be_visible()
    assert not page.evaluate("calls.some(x=>x[0]==='install'||x[0]==='check')")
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
