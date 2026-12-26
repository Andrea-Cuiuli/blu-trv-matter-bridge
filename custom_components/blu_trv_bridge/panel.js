// SPDX-License-Identifier: Apache-2.0
const vendorUpdate = "https://shelly-api-docs.shelly.cloud/docs-ble/common/#support-over-the-air-firmware-update-ota";
const pretty = (value, unit = "") => value == null ? "Unknown" : value + unit;
const valveRequestResult = r => {
  const {target,stage,result} = r.position_receipt;
  if (stage === "verified" && result === 0) return "Confirmed on delayed read";
  // A later poll tells us the current opening, never whether a lost reply was sent.
  if (result === 7 && ["write acknowledgement","first readback","delayed readback"].includes(stage)) {
    const when = stage === "write acknowledgement" ? "before acknowledgement" : "during "+stage;
    const current = !r.available || r.position == null ? "Current opening unknown" :
      r.position === target ? "Current reading matches" : "Now reporting "+r.position+"%";
    return "Bluetooth disconnected "+when+" (code 7) · "+current;
  }
  return "Failed at "+stage+" (code "+result+")";
};
const otaStates = ["Unknown","Idle","Checking","Query delayed","Downloading","Applying","Application delayed","Rolling back","Waiting for user consent"];
const otaState = code => otaStates[code] || pretty(code);
const element = (tag, text, css) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (css) el.className = css;
  return el;
};
const card = title => {
  const el = element("section");
  el.append(element("h2", title));
  return el;
};
const button = (label, handler) => {
  const el = element("button", label);
  el.onclick = handler;
  return el;
};
const link = (label, href) => {
  const el = element("a", label);
  el.href = href;
  return el;
};
const field = (parent, label, input) => {
  const wrap = element("label", label);
  input.setAttribute("aria-label", label);
  wrap.append(input);
  parent.append(wrap);
  return input;
};
const select = (entries, current) => {
  const el = element("select");
  for (const [key, name] of entries) el.add(new Option(name, key));
  if (current != null) el.value = current;
  return el;
};
const style = `
:host{display:block;height:100%;overflow:auto;background:var(--primary-background-color);color:var(--primary-text-color);font:normal 1rem/1.5 Inter,system-ui,sans-serif}
header,main{max-width:68rem;margin:auto;padding:1rem clamp(.9rem,4vw,2rem)}
header{display:flex;align-items:center;gap:1rem}h1{font-size:1.5rem;margin:0}h2{font-size:1.15rem;margin:0 0 .65rem}
section{background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:12px;margin:0 0 1rem;padding:1rem}section section{margin:.85rem 0 0}
button,select,input{font:inherit;color:inherit;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:6px;padding:.45rem .65rem;max-width:100%;box-sizing:border-box}
button,a{cursor:pointer;color:var(--primary-color);font-weight:550}button{margin:.25rem .6rem .25rem 0}button:disabled{opacity:.5}
label{display:inline-flex;vertical-align:bottom;flex-direction:column;gap:.2rem;margin:.4rem .6rem .4rem 0;max-width:100%;font-size:.9rem}input[type=number]{width:6rem}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(8.3rem,1fr));gap:.6rem;margin:.6rem 0}dt{font-size:.82rem;color:var(--secondary-text-color)}dd{margin:0;font-variant-numeric:tabular-nums}
p,dd{overflow-wrap:anywhere}p{margin:.5rem 0}details{border-top:1px solid var(--divider-color);padding:.65rem 0;margin-top:.5rem}summary{cursor:pointer;font-weight:600}
[role=status]:not(:empty){padding:.65rem 1rem;border-left:3px solid var(--primary-color);margin-bottom:1rem}a{display:inline-block;margin:.3rem .8rem .3rem 0}main:has([aria-busy=true]) button{cursor:progress}
`;

class BridgePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:"open"});
    this.pending = false;
    this.updates = new Map();
    this.otaReports = new Map();
    this.releases = new Map();
    this.bindings = new Map();
    this.expanded = new Set();
  }
  set hass(value) {
    this.ha = value;
    if (this.isConnected && !this.started) this.start();
  }
  connectedCallback() { if (this.ha && !this.started) this.start(); }
  disconnectedCallback() { clearInterval(this.timer); this.started = false; }
  start() {
    this.started = true;
    this.shadowRoot.innerHTML = "<style></style><header></header><main><div role='status' aria-live='polite'></div><article></article></main>";
    this.shadowRoot.querySelector("style").textContent = style;
    this.shadowRoot.querySelector("header").append(button("☰", () =>
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", {bubbles:true, composed:true}))), element("h1","BLU TRV Bridge"));
    this.signature = undefined;
    this.body = this.shadowRoot.querySelector("article");
    this.notice = this.shadowRoot.querySelector("[role=status]");
    this.refresh();
    this.timer = setInterval(() => this.refresh(), 5000);
  }
  call(action, key = "", data = {}) {
    return this.ha.callWS({type:"blu_trv_bridge/manage", action, key, data});
  }
  async refresh(force = false) {
    if (this.reading || (this.pending && !force)) return;
    this.reading = true;
    try {
      const data = await this.call("snapshot");
      this.data = data;
      const guide = this.enrolling;
      if (guide?.started && !guide.interviewed && Date.now() - guide.started > 35000) {
        guide.interviewed = true;
        await this.call("interview", guide.bridge);
      }
      // Update readings without replacing a file picker or a form the user is editing.
      const signature = JSON.stringify([data.bridges.map(b => [b.key,b.name,b.version,b.pairing_modes,b.radiators.map(r => [r.key,r.device,r.name,r.area,r.identified,r.shelly_port,r.shelly_device,r.shelly_name,r.valve_only_ready,r.mode,r.available])]),
        data.sensors.map(s => [s.key,s.name,s.area]),data.areas]);
      if (force || this.signature !== signature || (this.enrolling && !this.editing())) {
        this.signature = signature;
        this.render();
      } else this.readings();
    } catch (e) { this.notice.textContent = e.message || String(e); }
    finally { this.reading = false; }
  }
  editing() { return ["INPUT","SELECT"].includes(this.shadowRoot.activeElement?.tagName); }
  async run(job, success) {
    if (this.pending) return;
    this.pending = true;
    this.notice.textContent = "Working…";
    try {
      await job();
      this.notice.textContent = typeof success === "function" ? success() : success;
      await this.refresh(true);
    } catch (e) { this.notice.textContent = e.message || String(e); }
    finally { this.pending = false; }
  }
  details(parent, title, key, open) {
    const el = element("details");
    el.append(element("summary",title));
    el.open = this.expanded.has(key);
    el.ontoggle = () => {
      if (!el.isConnected) return;
      if (el.open) {
        this.expanded.add(key);
        if (open) open(el);
      } else this.expanded.delete(key);
    };
    parent.append(el);
    return el;
  }
  render() {
    this.body.replaceChildren();
    this.live = new Map();
    if (!this.data.bridges.length) this.body.append(element("p","Commission the BLU TRV Matter Bridge with Home Assistant, then re-interview it from the Matter integration."));
    for (const b of this.data.bridges) {
      const box = card(b.name);
      this.body.append(box);
      this.live.set(b.key, element("p"));
      box.append(this.live.get(b.key), button("Add a TRV", () => {
        this.enrolling = {bridge:b.key, baseline:new Set(b.radiators.map(r => r.key)), mode:"0", started:null};
        this.render();
      }));
      box.append(button("Refresh TRVs", () => this.run(() => this.call("interview",b.key),"TRV list refreshed.")));
      if (!b.radiators.length) box.append(element("p","No enrolled TRVs are visible. If one is already paired, select Refresh TRVs."));
      if (b.device) box.append(link("Open bridge device", "/config/devices/device/" + b.device));
      if (this.enrolling?.bridge === b.key) this.enroll(box,b);
      this.gatewayUpdate(box,b);
      for (const r of b.radiators) this.trv(box,b,r);
    }
    this.readings();
  }
  readings() {
    for (const b of this.data.bridges) {
      const status = this.live.get(b.key);
      if (status) status.textContent = [b.available ? "Online" : "Offline",
        "S3 firmware " + pretty(b.firmware) + (b.version == null ? "" : " (build "+b.version+")"),
        "Update state " + otaState(b.ota_state), b.progress == null ? "" : b.progress+"%",
        b.requested ? (b.available && b.version === b.requested.version && b.firmware === b.requested.name ? "Running version matches request: " :
          "Last install requested: ")+b.requested.name : ""].filter(Boolean).join(" · ");
      for (const r of b.radiators) {
        const dl = this.live.get(r.key);
        if (!dl) continue;
        dl.replaceChildren();
        const readings = [["Availability", r.available ? "Reachable" : "Unavailable"],["Valve opening",pretty(r.position,"%")],
          ["TRV temperature",pretty(r.temperature," °C")],["Target",pretty(r.setpoint," °C")],["Battery",pretty(r.battery,"%")],
          ["Regulation",({0:"Valve only",4:"TRV"})[r.mode] || "Unknown"],
          ["Regulator sensor",r.remote == null ? "Unknown" : (r.remote & 1 ? "External" : "Internal")],
          ["Regulator reading",pretty(r.regulator," °C")],["Valve fault",r.fault == null ? "Unknown" : r.fault ? "Problem" : "Clear"],
          ["TRV firmware",pretty(r.firmware)],["Last HA report",r.last_report ? new Date(r.last_report).toLocaleTimeString() : "Unknown"]];
        if (r.position_receipt) {
          readings.push(["Last completed valve request",r.position_receipt.target+"% · "+valveRequestResult(r)]);
        }
        if (r.valve_settings) {
          const flag = value => value == null ? "Unknown" : value ? "Active" : "Inactive";
          readings.push(["Minimum opening",pretty(r.valve_settings.minimum,"%")],
            ["Valve boost",flag(r.valve_settings.boost)],["Temperature override",flag(r.valve_settings.override)]);
        }
        if (r.ble_poll && (!r.available || b.version >= 17)) {
          const {step,result,age} = r.ble_poll;
          const label = {waiting:"Waiting for first poll",queued:"Queued",connecting:"Connecting to TRV",security:"Securing the bonded link",
            services:"Discovering GATT services",reading:"Reading TRV attributes",configuring:"Checking TRV settings",
            binding:"Checking enrollment",local_key:"Checking stored bond",scanning:"Radio scanning",
            advertising:"Radio advertising",link_busy:"Radio connection busy",ble_scan:"Scanner busy",
            ble_unsynced:"Bluetooth host not ready",ble_busy:"Bluetooth busy",invalid:"Poll rejected"}[step] || step;
          const outcome = result > 0 ? "failed (code "+result+")" : result === 0 ? "completed" : result === -2 ? "poll deferred" : "pending";
          readings.push(["Last TRV Bluetooth poll",step === "waiting" ? label : label+" · "+outcome+" · "+age+" s ago"]);
        }
        if (r.staging_phase) {
          const phase = {
            waiting:b.version >= 13 ? "Waiting for a fresh TRV reading" : "Waiting for an enrolled TRV", clock:"Waiting for the Home Assistant clock",
            resolving:"Finding Shelly’s server", dns:"Could not resolve Shelly’s firmware server",
            thread_wait:"Waiting for the Thread interface",
            dns_no_nat64:"Lookup failed · no NAT64 route advertised on Thread",
            catalogue:"Checking Shelly’s catalogue", catalogue_error:"Could not read the catalogue over HTTPS",
            version:"Catalogue version did not advance", downloading:"Downloading the model image",
            memory:"Insufficient bridge PSRAM", download_error:"Firmware download incomplete",
            format:"Unsupported firmware image", changed:"Catalogue changed during download",
            local_wait:"Waiting for the local Home Assistant transfer", local_receiving:"Receiving firmware from Home Assistant",
            local_verify:"Comparing the bridge checksum with Shelly’s file", local_error:"Local transfer incomplete",
            ready:"Ready · "+pretty(r.staged_build)
          }[r.staging_phase];
          readings.push(["TRV firmware staging",r.staging_error || phase]);
        }
        if (r.maintenance) {
          readings.push(["Calibration",r.calibrated == null ? "Unknown" : r.calibrated ? "Calibrated" : "Uncalibrated"],
            ["TRV Bluetooth signal",pretty(r.rssi," dBm")]);
          if (r.calibration_request) readings.push(["Last calibration request",
            ["","Waiting for TRV readback","TRV confirmed calibrated","Failed","Unconfirmed","Queued"][r.calibration_request]]);
        }
        for (const [name,value] of readings) {
          const item = element("div");
          item.append(element("dt",name), element("dd",value)); dl.append(item);
        }
      }
    }
  }
  enroll(box,b) {
    const state = this.enrolling;
    const wizard = card("Enroll a TRV");
    box.append(wizard);
    const mode = field(wizard,"Control mode",select([["0","Valve only"],["4","TRV regulation"]],state.mode));
    const selected = state.mode === "0" ? "valve_only" : "regulated";
    const remote = (b.pairing_modes || []).includes(selected) || b.version >= 3;
    mode.disabled = Boolean(state.started);
    mode.onchange = () => { state.mode = mode.value; this.render(); };
    if (remote) {
      wizard.append(element("p","Short-press the pairing button beside the TRV battery cover. When bLE appears, select Start pairing. Put only one TRV in pairing mode."));
      const start = button("Start pairing", () => this.run(async () => {
        await this.call("pair",b.key,{mode:selected});
        state.baseline = new Set(b.radiators.map(r => r.key));
        state.started = Date.now();
      },"Pairing requested. Waiting for a bonded TRV to report its mode."));
      start.disabled = Boolean(state.started) || !b.available;
      wizard.append(start);
    } else if (b.version === 2) {
      wizard.append(element("p","For pairing from HA, update the S3 to 0.3.0. With 0.2.0, short-press the TRV pairing button. When bLE appears, hold S3 BOOT for " +
        (state.mode === "0" ? "2 seconds" : "6 seconds") + " and release it."));
      if (!state.started) wizard.append(button("I have pressed BOOT", () => {state.started=Date.now(); this.render();}));
    } else {
      wizard.append(element("p","Update the S3 to 0.3.0 to start pairing from Home Assistant."));
    }
    const candidates = b.radiators.filter(r => !state.baseline.has(r.key) && r.available && r.mode === Number(state.mode));
    if (state.started && !candidates.length) wizard.append(element("p",Date.now()-state.started > 90000 ?
      "No confirmed new TRV yet. Select Refresh TRVs. If none was added, check for a free slot, close the guide and try again." :
      "Waiting for a new TRV to reconnect and report the selected mode…"));
    else if (state.started && candidates.length) {
      const candidate = field(wizard,"Confirmed TRV",select(candidates.map(r => [r.key,r.name])));
      wizard.append(button("Name and assign room", () => {
        this.enrolling = null;
        this.expanded.add(candidate.value+"/name");
        this.render();
      }));
    }
    wizard.append(button("Refresh bridge devices", () => this.run(() => this.call("interview",b.key),"Bridge interview finished.")));
    wizard.append(button("Close guide", () => { this.enrolling = null; this.render(); }));
  }
  trv(box,b,r) {
    const area = this.data.areas[r.area];
    const panel = card(r.name + (area ? " · "+area : ""));
    box.append(panel);
    const dl = element("dl");
    this.live.set(r.key,dl); panel.append(dl);
    if (r.device) panel.append(link("Open TRV device", "/config/devices/device/" + r.device));
    if (r.identified === false) {
      panel.append(element("p",b.version === 3 ?
        "S3 firmware 0.3.0 can report an empty TRV identity. Update the bridge S3 to 0.3.1 or later, then select Refresh TRVs to enable the controls." :
        "The bridge reports this TRV. Select Refresh TRVs to confirm its identity and enable the controls."));
      this.shelly(panel,r);
      return;
    }
    const heating = this.details(panel,"Heating controls",r.key+"/control");
    for (const [action,label,initial] of [["position","Opening (%)",r.position],["setpoint","Setpoint (°C)",r.setpoint]]) {
      const input = field(heating,label,element("input")); input.type = "number";
      input.step = action === "position" ? "1" : "0.1";
      if (action === "position") {input.min=0; input.max=100;}
      input.value = initial ?? "";
      heating.append(button(action === "position" ? "Set opening" : "Set temperature", () => {
        if (!input.value || !input.reportValidity()) return;
        this.run(() => this.call(action,r.key,{value:input.valueAsNumber}),"Command sent. The reading updates after TRV confirmation.");
      }));
    }
    heating.append(button("Close valve", () => this.run(() => this.call("position",r.key,{value:0}),"Close sent. Waiting for TRV readback.")));
    if (r.maintenance) {
      const maintenance = this.details(panel,"TRV maintenance",r.key+"/maintenance");
      const mode = field(maintenance,"Automatic temperature control",select(
        [["","Choose mode"],["0","Valve only"],["4","TRV regulation"]],r.mode == null ? "" : String(r.mode)));
      const change = button("Apply control mode", () => {
        if (!mode.value || !confirm(mode.value === "4" ?
          "Let the TRV regulate its opening using its current temperature target?" :
          "Switch to valve-only control? The current opening can persist until the next position command.")) return;
        this.run(() => this.call("regulator",r.key,{enable:mode.value === "4"}),"Mode requested. Check Regulation for the TRV readback.");
      });
      const calibrate = button("Calibrate TRV", () => {
        if (confirm("Start mechanical calibration on "+r.name+"? Keep the TRV mounted. Its valve moves and heating control pauses briefly."))
          this.run(() => this.call("calibrate",r.key),"Calibration requested. Check Last calibration request for the result.");
      });
      calibrate.disabled = change.disabled = !r.available;
      maintenance.append(change,calibrate);
    }
    const naming = this.details(panel,"Device names and room",r.key+"/name");
    const name = field(naming,"Matter TRV name",element("input")); name.value = r.name; name.maxLength=80;
    const room = field(naming,"Matter TRV room",select([["","No room"],...Object.entries(this.data.areas)], r.area || ""));
    let compatibleName;
    if (r.shelly_device) {
      compatibleName = field(naming,"Shelly-compatible TRV name",element("input"));
      compatibleName.value = r.shelly_name || "";
      compatibleName.maxLength = 80;
    }
    naming.append(button("Save changes", () => {
      const changes = {};
      if (name.value !== r.name) changes.name = name.value;
      if (room.value !== (r.area || "")) changes.area = room.value;
      if (compatibleName && compatibleName.value !== (r.shelly_name || "")) changes.shelly_name = compatibleName.value;
      this.run(() => this.call("name",r.key,changes),"TRV details saved.");
    }));
    this.sensor(panel,r);
    this.shelly(panel,r);
    const update = this.details(panel,"TRV firmware",r.key+"/update");
    update.append(button("Check TRV firmware", () => this.run(async () => {
      this.releases.set(r.key,await this.call("releases",r.key));
    },"Shelly firmware catalogue checked.")));
    const installState = {
      checking: "Checking the enrolled TRV",
      handover: "Waiting for the TRV to enter its bootloader",
      searching: "Connecting to this TRV’s bootloader",
      transferring: "Transferring firmware: " + r.trv_update_percent + "%",
      confirming: "Waiting for the restarted TRV to report its build",
      confirmed: "The TRV confirmed the updated build",
      failed: "The bridge could not start the transfer",
      uncertain: "The updated build was not confirmed. Check the TRV and its recovery guide."
    }[r.trv_update_state];
    if (installState) update.append(element("p",installState));
    const release = this.releases.get(r.key);
    if (release) update.append(element("p","Shelly’s current TRV build: "+release.build));
    if (release?.verified_digest && r.staged_build === release.build && r.staging_phase === "ready")
      update.append(element("p","Staged image verified against Shelly · SHA-256 "+release.verified_digest));
    update.append(link("Open Home Assistant updates","/config/updates"),
      element("p",r.trv_update_build && (!release || release.build === r.trv_update_build)
        ? (r.shelly_device ? "Open Settings → Updates → Shelly and select this TRV to install an available release." : "Connect this TRV to the Shelly integration to install a supported release from Settings → Updates.")
        : "Shelly BLE Debug can install the manufacturer’s release from a nearby phone."),
      link("Open Shelly’s update guide and app downloads",vendorUpdate));
  }
  shelly(panel,r) {
    const compatibility = this.details(panel,"Shelly compatibility",r.key+"/shelly");
    if (r.identified === false) {
      compatibility.append(element("p","A confirmed Matter enrollment identity is required to connect this TRV."));
      return;
    }
    if (r.shelly_device) compatibility.append(link("Open Shelly TRV device","/config/devices/device/"+r.shelly_device));
    if (r.shelly_port) {
      compatibility.append(element("p","In Better Thermostat, select the climate entity from "+(r.shelly_name || "the Shelly-compatible TRV")+" and use your valve-position controller. Local Shelly address: 127.0.0.1, port "+r.shelly_port+"."),
        button("Stop Shelly compatibility",()=>this.run(()=>this.call("shelly_disconnect",r.key),
          "Compatibility stopped. You can remove its entry from the Shelly integration.")));
    }
    if (!r.shelly_device) {
      const enable = button("Connect to Shelly integration",()=>this.run(()=>this.call("shelly_connect",r.key),
        "Shelly setup completed. Select its climate entity in Better Thermostat."));
      enable.disabled = !(r.valve_only_ready || (r.maintenance && r.available && [0,4].includes(r.mode)));
      compatibility.append(element("p","Create the Shelly climate device and valve-position number. Choose Valve only when Better Thermostat controls the opening."),enable);
    }
  }
  sensor(panel,r) {
    const controls = this.details(panel,"Regulator room sensor",r.key+"/source", () => {
      if (!this.bindings.has(r.key)) load();
    });
    const current = element("p","Reading assignment…");
    const options = [["","Use internal sensor"],...this.data.sensors.map(s => [s.key,
      [s.name,this.data.areas[s.area],"endpoint "+s.ep, s.available ? pretty(s.temperature," °C") : "Offline"].filter(Boolean).join(" · ")])];
    const choice = field(controls,"Temperature source",select(options));
    const display = () => {
      const targets = this.bindings.get(r.key);
      choice.disabled = !Array.isArray(targets);
      if (!Array.isArray(targets)) return;
      current.textContent = "Assigned: " + (targets.map(k => options.find(o => o[0]===k)?.[1] || "Missing sensor "+k).join(", ") || "Internal sensor");
      choice.value = targets[0] || "";
    };
    const load = async () => {
      this.bindings.set(r.key,null);
      try { this.bindings.set(r.key,await this.call("source",r.key)); display(); }
      catch(e) {this.bindings.delete(r.key);current.textContent=e.message || String(e);}
    };
    controls.append(current,button("Refresh assignment",load),button("Apply source", () => {
      if (choice.disabled) return;
      let pending = false;
      this.run(async () => {
        const result = await this.call("assign",r.key,{sensor:choice.value});
        this.bindings.set(r.key,result.targets);
        pending = result.cleanup_pending;
      }, () => pending ? "Assignment verified. Permission cleanup is pending and will retry automatically." :
        "Assignment verified. Check the regulator sensor and reading for TRV confirmation.");
    }));
    display();
  }
  gatewayUpdate(box,b) {
    const settings = this.details(box,"Bridge firmware",b.key+"/firmware");
    const file = field(settings,"S3 Matter image",element("input")); file.type="file"; file.accept=".ota";
    settings.append(button("Import image", () => {
      if (!file.files.length) return;
      this.run(async () => {
        const response = await this.ha.fetchWithAuth("/api/blu_trv_bridge/image/"+b.key,
          {method:"POST",body:file.files[0],headers:{"Content-Type":"application/octet-stream"}});
        if (!response.ok) throw Error((await response.json()).error || "Import failed");
        this.updates.delete(b.key);
      },"Image imported. Check for an update to review the target.");
    }),button("Check for update", () => this.run(async () => {
      this.updates.set(b.key,await this.call("check",b.key));
    },"Version check finished.")));
    if (this.updates.has(b.key)) {
      const update = this.updates.get(b.key);
      settings.append(element("p",update ? "Available: "+update.name+" (version "+update.version+")" : "No newer version is available."));
      if (update) settings.append(button("Install "+update.name, () => {
        if (window.confirm("Install "+update.name+" on "+b.name+"? The bridge will restart.")) {
          this.run(async () => {await this.call("install",b.key,{version:update.version});this.updates.delete(b.key);},
            "Install requested. Check the bridge’s running version after restart.");
        }
      }));
    }
    settings.append(button("Read S3 update status", () => this.run(async () => {
      this.otaReports.delete(b.key);
      this.render();
      const report = await this.call("s3_update_status",b.key);
      this.otaReports.set(b.key,{...report,readAt:new Date().toLocaleTimeString()});
    },"S3 update status read from the bridge.")));
    const report = this.otaReports.get(b.key);
    if (report) {
      settings.append(element("p",[
        "Read at "+report.readAt,"Running build "+report.build,otaState(report.state),
        report.progress == null ? "" : report.progress+"%",
        report.possible === false ? "S3 reports updates are unavailable" :
          report.build >= 14 && report.possible === true ? "S3 ready for another update" : ""
      ].filter(Boolean).join(" · ")));
      const reasons = ["Unknown","Success","Failure","Timeout","Provider delay"];
      if (report.events.length) {
        settings.append(element("p","Recent S3 update events (newest first)"));
        const list = element("ul");
        for (const e of [...report.events].reverse()) {
          let text;
          if (e.type === 0) text = [otaState(e.previousState)+" → "+otaState(e.newState),reasons[e.reason] || pretty(e.reason),
            e.targetSoftwareVersion == null ? "" : "build "+e.targetSoftwareVersion];
          else if (e.type === 2) text = ["Download error","build "+pretty(e.softwareVersion),pretty(e.bytesDownloaded," bytes received"),
            e.progressPercent == null ? "" : e.progressPercent+"%",e.platformCode == null ? "" : "platform code "+e.platformCode];
          else text = ["Applied build "+pretty(e.softwareVersion)];
          list.append(element("li",["#"+e.number,...text].filter(Boolean).join(" · ")));
        }
        settings.append(list);
      }
      if (report.history === "unsupported") settings.append(element("p","Reading event history requires Matter Server schema 14 and a compatible HA Matter client."));
      else if (report.history === "incomplete") settings.append(element("p","The S3 could not return its complete update event history."));
      else if (!report.events.length) settings.append(element("p","No retained S3 update events were returned."));
    }
    settings.append(element("p","The H2 Thread radio uses a separate USB firmware image."));
  }
}
const panelName = "blu-trv-bridge-panel-" + new URL(import.meta.url).searchParams.get("v");
if (!customElements.get(panelName)) customElements.define(panelName, BridgePanel);
