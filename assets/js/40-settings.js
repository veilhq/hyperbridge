/* === Hyperbridge: settings view === */
(function () {
  "use strict";

  var ACCESS_LABELS = { open: "Open", none: "Unavailable" };
  var sources = [];
  var view, list, library, opener, followList, followInput, followError;
  var followed = [];
  var FOLLOW_PAGE = 48;
  var KIND_LABELS = { channel: "Channels", user: "Users", pinterest: "Boards", tumblr: "Blogs", rss: "Sites" };
  var KIND_CHIPS = { user: "User", pinterest: "Board", tumblr: "Blog", rss: "Site" };
  var followKind = "";
  var followShown = FOLLOW_PAGE;

  function api() { return window.pywebview && window.pywebview.api; }

  function toast(variant, message) {
    if (window.HvToast) window.HvToast.show({ variant: variant, message: message });
  }

  function makeEl(tag, className, text) {
    var el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  function buildRow(source) {
    var row = makeEl("div", "settings-row");
    if (!source.available) row.setAttribute("data-unavailable", "true");
    var text = makeEl("span", "settings-row-text");
    text.appendChild(makeEl("span", "settings-row-name", source.name));
    text.appendChild(makeEl("span", "settings-row-desc", source.description));
    var chip = makeEl("span", "status-chip status-chip-outlined-muted", ACCESS_LABELS[source.access] || "");
    row.appendChild(text);
    row.appendChild(chip);
    return row;
  }

  function render() {
    list.textContent = "";
    sources.forEach(function (source) { list.appendChild(buildRow(source)); });
  }

  function showFollowError(message) {
    followError.textContent = message || "";
    followError.hidden = !message;
  }

  function kindOf(item) { return KIND_LABELS[item.kind] ? item.kind : "channel"; }

  // Returns the followed sources matching the type chips and filter box, grouped by type then label.
  function visibleFollowed() {
    var needle = $("#follow-filter").value.trim().toLowerCase();
    return followed.filter(function (item) {
      if (followKind && kindOf(item) !== followKind) return false;
      return !needle || (item.label || "").toLowerCase().indexOf(needle) !== -1 || (item.url || "").toLowerCase().indexOf(needle) !== -1;
    }).sort(function (a, b) {
      var order = Object.keys(KIND_LABELS);
      return order.indexOf(kindOf(a)) - order.indexOf(kindOf(b)) || (a.label || a.url).toLowerCase().localeCompare((b.label || b.url).toLowerCase());
    });
  }

  // Paints the type chips with counts; hidden until a second type exists.
  function renderFollowKinds() {
    var box = $("#follow-kinds");
    box.textContent = "";
    var counts = {};
    followed.forEach(function (item) { counts[kindOf(item)] = (counts[kindOf(item)] || 0) + 1; });
    var kinds = Object.keys(KIND_LABELS).filter(function (kind) { return counts[kind]; });
    if (followKind && !counts[followKind]) followKind = "";
    [["", "All", followed.length]].concat(kinds.map(function (kind) { return [kind, KIND_LABELS[kind], counts[kind]]; })).forEach(function (entry) {
      var chip = makeEl("button", "nav-tab", entry[1] + " " + entry[2]);
      chip.type = "button";
      chip.setAttribute("aria-pressed", entry[0] === followKind ? "true" : "false");
      chip.classList.toggle("nav-tab-active", entry[0] === followKind);
      chip.addEventListener("click", function () { followKind = entry[0]; followShown = FOLLOW_PAGE; renderFollowed(); });
      box.appendChild(chip);
    });
  }

  function renderFollowed() {
    followList.textContent = "";
    $("#follow-tools").hidden = followed.length < 2;
    renderFollowKinds();
    var found = visibleFollowed();
    var more = $("#follow-more");
    more.hidden = found.length <= followShown;
    more.textContent = "Show more (" + (found.length - followShown) + " left)";
    if (followed.length && !found.length) followList.appendChild(makeEl("span", "settings-row-desc", "No followed sources match."));
    found.slice(0, followShown).forEach(function (item) {
      var row = makeEl("div", "settings-row");
      var text = makeEl("span", "settings-row-text");
      text.appendChild(makeEl("span", "settings-row-name", item.label || item.url));
      text.appendChild(makeEl("span", "settings-row-desc", item.url));
      var remove = makeEl("button", "action-button action-button-ghost", "Remove");
      remove.type = "button";
      remove.setAttribute("aria-label", "Stop following " + (item.label || item.url));
      remove.addEventListener("click", function () {
        var bridge = api();
        Promise.resolve(bridge.unfollow_source(item.id)).then(function () {
          followed = followed.filter(function (other) { return other.id !== item.id; });
          renderFollowed();
        }).catch(function () { toast("error", "Could not remove."); });
      });
      row.appendChild(text);
      row.appendChild(makeEl("span", "status-chip status-chip-outlined-muted", KIND_CHIPS[item.kind] || "Channel"));
      row.appendChild(remove);
      followList.appendChild(row);
    });
  }

  function follow(event) {
    event.preventDefault();
    var bridge = api();
    var url = followInput.value.trim();
    if (!bridge || !url) return;
    showFollowError("");
    var button = $("#follow-add");
    button.disabled = true;
    Promise.resolve(bridge.follow_source(url)).then(function (result) {
      if (!result || !result.ok) { showFollowError(result && result.error ? result.error : "Could not follow that link."); return; }
      followInput.value = "";
      if (!followed.some(function (item) { return item.id === result.item.id; })) followed.push(result.item);
      renderFollowed();
    }).catch(function () { showFollowError("Could not follow that link."); }).then(function () { button.disabled = false; });
  }

  function loadFollowed() {
    var bridge = api();
    if (!bridge || !bridge.list_followed) return;
    Promise.resolve(bridge.list_followed()).then(function (result) {
      followed = result || [];
      renderFollowed();
    }).catch(function () {});
  }

  function bytes(count) {
    var units = ["bytes", "KB", "MB", "GB", "TB"];
    var value = count || 0, unit = 0;
    while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
    return (unit ? value.toFixed(value < 10 ? 1 : 0) : value) + " " + units[unit];
  }

  // Fills the Storage panel: the total, its split by kind, and the downscale switch.
  function loadStorage() {
    var bridge = api();
    if (!bridge || !bridge.get_storage) return;
    Promise.resolve(bridge.get_storage()).then(function (result) {
      if (!result) return;
      $("#storage-total").textContent = bytes(result.total);
      var parts = ["Originals " + bytes(result.originals), "thumbnails " + bytes(result.thumbnails)];
      if (result.screenshots) parts.push("screenshots " + bytes(result.screenshots));
      parts.push("database " + bytes(result.database));
      $("#storage-breakdown").textContent = parts.join(", ") + ".";
      $("#downscale-switch").setAttribute("aria-checked", result.downscale ? "true" : "false");
    }).catch(function () {});
  }

  function initStorage() {
    var control = $("#downscale-switch");
    control.addEventListener("click", function () {
      var bridge = api();
      if (!bridge || !bridge.set_downscale) return;
      var on = control.getAttribute("aria-checked") !== "true";
      control.disabled = true;
      Promise.resolve(bridge.set_downscale(on)).then(function (result) {
        control.setAttribute("aria-checked", result && result.downscale ? "true" : "false");
      }).catch(function () { toast("error", "Could not change that setting."); }).then(function () { control.disabled = false; });
    });
  }

  // Shows how many entries failed to capture, with a button to try them all again.
  function loadFailed() {
    var bridge = api();
    if (!bridge || !bridge.failed_count) return;
    Promise.resolve(bridge.failed_count()).then(function (count) {
      $("#failed-desc").textContent = count ? entries(count) + " could not be captured. Open one to see why." : "None. Every link was captured.";
      $("#failed-retry").hidden = !count;
    }).catch(function () {});
  }

  function initFailed() {
    var button = $("#failed-retry");
    button.addEventListener("click", function () {
      var bridge = api();
      if (!bridge || !bridge.retry_failed) return;
      button.disabled = true;
      Promise.resolve(bridge.retry_failed()).then(function (count) {
        toast(count ? "success" : "error", count ? "Retrying " + entries(count) + "." : "Nothing to retry. Pasted and dropped images have no source link.");
        if (count) document.dispatchEvent(new CustomEvent("hyperbridge:changed"));
        loadFailed();
      }).catch(function () { toast("error", "Could not retry."); }).then(function () { button.disabled = false; });
    });
  }

  var DEFAULT_FIELDS = [
    { panel: "#defaults-library", key: "library_order", name: "Order", desc: "How entries are sorted.",
      options: [["newest", "Newest"], ["color", "Color"], ["oldest", "Oldest"], ["title", "Title"], ["source", "Source"], ["random", "Random"]] },
    { panel: "#defaults-library", key: "library_group", name: "Group by", desc: "Whether entries are gathered under headings.",
      options: [["", "None"], ["color", "Color"], ["year", "Year"], ["source", "Source"]] },
    { panel: "#defaults-library", key: "library_columns", name: "Columns", desc: "Columns added to or taken from what fits the window. Fit uses the window width alone.",
      options: [[-2, "-2"], [-1, "-1"], [0, "Fit"], [1, "+1"], [2, "+2"]] },
    { panel: "#defaults-sets", key: "sets_sort", name: "Sort sets", desc: "The order of set cards in the Sets view.",
      options: [["recent", "Recent"], ["name", "Name"], ["size", "Size"]] },
    { panel: "#defaults-sets", key: "sets_rail_collapsed", name: "Auto-hide the sidebar", desc: "Start with the set sidebar tucked away until you point at it." },
    { panel: "#defaults-sets", key: "lightbox_fit", name: "Viewer", desc: "Whether an opened image fills the space or shows whole with margins.",
      options: [["fill", "Fill"], ["fit", "Whole"]] },
    { panel: "#defaults-discover", key: "feed_ai", name: "AI-labeled images", desc: "Hold them back, blur them until selected, or show them as they are.",
      options: [["hide", "Hide"], ["blur", "Blur"], ["show", "Show"]] },
    { panel: "#defaults-discover", key: "discover_new_sources", name: "New sources", desc: "How much of Discover comes from Are.na channels and people you do not follow yet, found from your saves and tags.",
      options: [["off", "Off"], ["few", "Few"], ["some", "Some"], ["more", "More"]] },
    { panel: "#defaults-discover", key: "discover_offer_keeps", name: "Offer to follow after", desc: "Images saved from a new source before Discover asks whether to follow it.",
      options: [[2, "2"], [3, "3"], [5, "5"]] },
    { panel: "#defaults-discover", key: "discover_drop_skips", name: "Drop a new source after", desc: "Images dismissed from a new source, with none saved, before it stops appearing.",
      options: [[5, "5"], [8, "8"], [12, "12"]] },
    { panel: "#defaults-screensaver", key: "screensaver_idle", name: "Start after", desc: "Minutes without input before Glyph Chase starts.",
      options: [[0, "Off"], [5, "5"], [10, "10"], [30, "30"]] },
    { panel: "#defaults-screensaver", key: "screensaver_hue", name: "Hue", desc: "Cycle between blue and red, or hold one.",
      options: [["morph", "Cycle"], ["blue", "Blue"], ["red", "Red"]] },
    { panel: "#defaults-screensaver", key: "screensaver_base", name: "Base", desc: "The field under the glyphs: the era's hue, black, or grey.",
      options: [["color", "Color"], ["black", "Black"], ["grey", "Grey"]] },
    { panel: "#defaults-screensaver", key: "screensaver_mirror", name: "Mirror", desc: "Reflect the left half across the vertical centerline." }
  ];
  var defaults = null;
  var defaultControls = {};

  // Marks the saved value on each default's control.
  function paintDefaults() {
    if (!defaults) return;
    DEFAULT_FIELDS.forEach(function (field) {
      var control = defaultControls[field.key];
      var value = defaults[field.key];
      if (!field.options) { control.setAttribute("aria-checked", value ? "true" : "false"); return; }
      var index = 0;
      Array.prototype.forEach.call(control.children, function (button, position) {
        var on = field.options[position][0] === value;
        button.setAttribute("aria-pressed", on ? "true" : "false");
        if (on) index = position;
      });
      control.style.setProperty("--segment-index", index);
    });
  }

  // Shows the new value at once, stores it, and puts the old value back if the bridge refuses it.
  function saveDefault(key, value, control) {
    var bridge = api();
    if (!bridge || !bridge.set_default || !defaults) return;
    var previous = defaults[key];
    defaults[key] = value;
    paintDefaults();
    control.setAttribute("aria-busy", "true");
    function revert(message) {
      defaults[key] = previous;
      toast("error", message || "Could not save that default.");
    }
    Promise.resolve(bridge.set_default(key, value)).then(function (result) {
      if (!result || !result.ok) { revert(result && result.error); return; }
      defaults = result.defaults;
      document.dispatchEvent(new CustomEvent("hyperbridge:defaults", { detail: defaults }));
    }).catch(function () { revert(); }).then(function () {
      control.removeAttribute("aria-busy");
      paintDefaults();
    });
  }

  // Builds one row per default: a segmented control for a choice, a switch for on or off.
  function buildDefaults() {
    DEFAULT_FIELDS.forEach(function (field) {
      var row = makeEl("div", "settings-row");
      var text = makeEl("span", "settings-row-text");
      var name = makeEl("span", "settings-row-name", field.name);
      name.id = "default-" + field.key + "-name";
      var desc = makeEl("span", "settings-row-desc", field.desc);
      desc.id = "default-" + field.key + "-desc";
      text.appendChild(name);
      text.appendChild(desc);
      row.appendChild(text);
      var control;
      if (field.options) {
        control = makeEl("div", "segmented");
        control.setAttribute("role", "group");
        control.setAttribute("aria-labelledby", name.id);
        control.style.setProperty("--segment-count", field.options.length);
        field.options.forEach(function (option) {
          var button = makeEl("button", "segmented-option", option[1]);
          button.type = "button";
          button.setAttribute("aria-pressed", "false");
          button.addEventListener("click", function () {
            if (defaults && defaults[field.key] === option[0]) return;
            saveDefault(field.key, option[0], control);
          });
          control.appendChild(button);
        });
      } else {
        control = makeEl("button", "switch");
        control.type = "button";
        control.setAttribute("role", "switch");
        control.setAttribute("aria-checked", "false");
        control.setAttribute("aria-labelledby", name.id);
        control.setAttribute("aria-describedby", desc.id);
        control.appendChild(makeEl("span", "switch-goo"));
        control.addEventListener("click", function () {
          saveDefault(field.key, control.getAttribute("aria-checked") !== "true", control);
        });
      }
      defaultControls[field.key] = control;
      row.appendChild(control);
      $(field.panel).appendChild(row);
    });
  }

  function loadDefaults() {
    var bridge = api();
    if (!bridge || !bridge.get_defaults) return;
    Promise.resolve(bridge.get_defaults()).then(function (result) {
      if (!result) return;
      defaults = result;
      paintDefaults();
    }).catch(function () {});
  }

  function load() {
    loadFollowed();
    loadStorage();
    loadFailed();
    loadDefaults();
    var bridge = api();
    if (!bridge || !bridge.list_feed_sources) return Promise.resolve();
    return Promise.resolve(bridge.list_feed_sources()).then(function (result) {
      sources = result || [];
      render();
    }).catch(function () {});
  }

  // Runs a library export or import through the bridge, disabling both buttons while it works.
  function transfer(method, working, done) {
    var bridge = api();
    if (!bridge || !bridge[method]) return;
    var buttons = [$("#library-export"), $("#library-import")];
    buttons.forEach(function (button) { button.disabled = true; });
    Promise.resolve(bridge[method]()).then(function (result) {
      if (!result || result.status === "failed") toast("error", (result && result.error) || "Something went wrong.");
      else if (result.status !== "cancelled") done(result);
    }).catch(function () { toast("error", "Something went wrong."); }).then(function () {
      buttons.forEach(function (button) { button.disabled = false; });
    });
    toast("info", working);
  }

  function entries(count) { return count + (count === 1 ? " entry" : " entries"); }

  // Wires the local-network Share and Fetch controls in the Library section.
  function initShare() {
    var start = $("#share-start"), stop = $("#share-stop"), info = $("#share-info");
    var timer = null;
    function show(sharing, text) {
      start.hidden = sharing;
      stop.hidden = !sharing;
      info.hidden = !sharing;
      info.textContent = text || "";
    }
    function clear() { if (timer) { clearInterval(timer); timer = null; } }
    function halt() { clear(); show(false); }
    start.addEventListener("click", function () {
      var bridge = api();
      if (!bridge || !bridge.start_share) return;
      Promise.resolve(bridge.start_share()).then(function (result) {
        if (!result || result.status !== "sharing") { toast("error", (result && result.error) || "Could not start sharing."); return; }
        var left = result.seconds;
        function paint() {
          var minutes = Math.floor(left / 60), seconds = left % 60;
          show(true, "Address " + (result.addresses || [result.address]).join(" or ") + ", code " + result.code + ". Closes in " + minutes + ":" + (seconds < 10 ? "0" : "") + seconds + ".");
        }
        clear();
        paint();
        timer = setInterval(function () { left -= 1; if (left <= 0) halt(); else paint(); }, 1000);
      }).catch(function () { toast("error", "Could not start sharing."); });
    });
    stop.addEventListener("click", function () {
      var bridge = api();
      halt();
      if (bridge && bridge.stop_share) bridge.stop_share();
    });
    $("#fetch-form").addEventListener("submit", function (event) {
      event.preventDefault();
      var bridge = api();
      var go = $("#fetch-go");
      var address = $("#fetch-address").value.trim(), code = $("#fetch-code").value.trim();
      if (!bridge || !bridge.fetch_from_share || !address || !code) return;
      go.disabled = true;
      toast("info", "Fetching new entries.");
      Promise.resolve(bridge.fetch_from_share(address, code)).then(function (result) {
        if (!result || result.status === "failed") { toast("error", (result && result.error) || "Something went wrong."); return; }
        toast("success", "Fetched " + entries(result.added) + (result.skipped ? ", " + result.skipped + " already here." : "."));
        if (result.added) document.dispatchEvent(new CustomEvent("hyperbridge:changed"));
      }).catch(function () { toast("error", "Something went wrong."); }).then(function () { go.disabled = false; });
    });
  }

  var MACHINE_ICONS = {
    laptop: '<path d="M18 5a2 2 0 0 1 2 2v8.526a2 2 0 0 0 .212.897l1.068 2.127a1 1 0 0 1-.9 1.45H3.62a1 1 0 0 1-.9-1.45l1.068-2.127A2 2 0 0 0 4 15.526V7a2 2 0 0 1 2-2z"/><path d="M20.054 15.987H3.946"/>',
    desktop: '<rect width="20" height="14" x="2" y="3" rx="2"/><line x1="8" x2="16" y1="21" y2="21"/><line x1="12" x2="12" y1="17" y2="21"/>'
  };
  MACHINE_ICONS.computer = MACHINE_ICONS.desktop;
  var MACHINE_LABELS = { laptop: "Laptop", desktop: "Desktop", computer: "Computer" };

  // Lists the machines found on the network and lets the Operator pair, sync or unpair; polls while Settings is open.
  function initSync() {
    var list = $("#sync-list"), info = $("#sync-info"), pairStart = $("#sync-pair-start"), pairStop = $("#sync-pair-stop");
    var timer = null, lastReceived = null, busy = false;
    var codes = {};

    function pad(value) { return (value < 10 ? "0" : "") + value; }

    function row(machine) {
      var item = document.createElement("div");
      item.className = "settings-row";
      item.setAttribute("data-machine", machine.id);
      item.classList.add("settings-machine");
      var kind = MACHINE_ICONS[machine.kind] ? machine.kind : "computer";
      var icon = document.createElement("span");
      icon.className = "settings-machine-icon";
      icon.setAttribute("role", "img");
      icon.setAttribute("aria-label", MACHINE_LABELS[kind]);
      icon.setAttribute("data-online", machine.online ? "true" : "false");
      icon.innerHTML = '<svg class="icon-glyph" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + MACHINE_ICONS[kind] + "</svg>";
      item.appendChild(icon);
      var text = document.createElement("span");
      text.className = "settings-row-text";
      var name = document.createElement("span");
      name.className = "settings-row-name";
      name.textContent = machine.name;
      var desc = document.createElement("span");
      desc.className = "settings-row-desc";
      desc.textContent = machine.paired ? (machine.online ? "Paired, on the network." : "Paired, not seen right now.") : "Showing a pairing code. Enter it to pair.";
      text.appendChild(name);
      text.appendChild(desc);
      item.appendChild(text);
      if (machine.paired) {
        var sync = document.createElement("button");
        sync.className = "action-button action-button-ghost";
        sync.type = "button";
        sync.textContent = "Sync";
        sync.disabled = !machine.online || busy;
        sync.addEventListener("click", function () { runSync(machine, sync); });
        var unpair = document.createElement("button");
        unpair.className = "action-button action-button-ghost";
        unpair.type = "button";
        unpair.textContent = "Unpair";
        unpair.addEventListener("click", function () {
          var bridge = api();
          if (bridge && bridge.unpair) Promise.resolve(bridge.unpair(machine.id)).then(poll);
        });
        item.appendChild(sync);
        item.appendChild(unpair);
      } else {
        var form = document.createElement("form");
        form.className = "settings-follow-form";
        form.autocomplete = "off";
        var input = document.createElement("input");
        input.className = "form-input settings-code";
        input.type = "text";
        input.inputMode = "numeric";
        input.maxLength = 6;
        input.placeholder = "Code";
        input.setAttribute("aria-label", "Pairing code shown on " + machine.name);
        input.value = codes[machine.id] || "";
        input.addEventListener("input", function () { codes[machine.id] = input.value; });
        var go = document.createElement("button");
        go.className = "action-button action-button-ghost";
        go.type = "submit";
        go.textContent = "Pair";
        form.appendChild(input);
        form.appendChild(go);
        form.addEventListener("submit", function (event) {
          event.preventDefault();
          var bridge = api();
          if (!bridge || !bridge.pair_with || !input.value.trim()) return;
          go.disabled = true;
          Promise.resolve(bridge.pair_with(machine.id, input.value.trim())).then(function (result) {
            if (!result || result.status === "failed") { toast("error", (result && result.error) || "Could not pair."); return; }
            delete codes[machine.id];
            toast("success", "Paired with " + result.name + ".");
            poll();
          }).catch(function () { toast("error", "Could not pair."); }).then(function () { go.disabled = false; });
        });
        item.appendChild(form);
      }
      return item;
    }

    function runSync(machine, button) {
      var bridge = api();
      if (!bridge || !bridge.sync_with || busy) return;
      busy = true;
      button.disabled = true;
      toast("info", "Syncing with " + machine.name + ".");
      syncOverlay.local = true;
      paintSyncOverlay();
      Promise.resolve(bridge.sync_with(machine.id)).then(function (result) {
        if (!result || result.status === "failed") { toast("error", (result && result.error) || "Could not sync."); return; }
        var got = result.pulled ? result.pulled.added : 0;
        var sent = result.pushed ? result.pushed.added : 0;
        var edits = (result.pulled ? result.pulled.updated : 0) + (result.pushed ? result.pushed.updated : 0);
        var removed = (result.pulled ? result.pulled.deleted : 0) + (result.pushed ? result.pushed.deleted : 0);
        toast(result.push_error ? "error" : "success", "Received " + entries(got) + ", sent " + entries(sent) + (edits ? ", synced " + edits + (edits === 1 ? " edit" : " edits") : "") + (removed ? ", removed " + removed : "") + "." + (result.push_error ? " " + result.push_error : ""));
        if (got || (result.pulled && (result.pulled.updated || result.pulled.deleted || result.pulled.sets))) document.dispatchEvent(new CustomEvent("hyperbridge:changed"));
      }).catch(function () { toast("error", "Could not sync."); }).then(function () { busy = false; syncOverlay.local = false; paintSyncOverlay(); poll(); });
    }

    var phoneInfo = $("#phone-info"), phoneCreate = $("#phone-create"), phoneOff = $("#phone-off");
    var phoneCopyToken = $("#phone-copy-token"), phoneCopyAddress = $("#phone-copy-address");
    var phoneToken = "", phoneAddress = "";

    // Copies text to the clipboard, falling back to a hidden field where the clipboard API is unavailable.
    function copyText(text, label) {
      function done() { toast("success", label + " copied."); }
      function fallback() {
        var field = document.createElement("textarea");
        field.value = text;
        field.setAttribute("readonly", "");
        field.style.position = "fixed";
        field.style.opacity = "0";
        document.body.appendChild(field);
        field.select();
        var ok = false;
        try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
        document.body.removeChild(field);
        if (ok) done(); else toast("error", "Could not copy.");
      }
      if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
      else fallback();
    }

    // Shows the phone capture state: the address to send links to, and the token once after it is created.
    function paintPhone(phone) {
      var enabled = !!(phone && phone.enabled);
      phoneCreate.textContent = enabled ? "New token" : "Create phone token";
      phoneOff.hidden = !enabled;
      phoneInfo.hidden = !enabled;
      phoneCopyToken.hidden = !(enabled && phoneToken);
      phoneCopyAddress.hidden = !enabled;
      if (!enabled) { phoneToken = ""; phoneAddress = ""; phoneInfo.textContent = ""; return; }
      var urls = phone.addresses.map(function (address) { return "http://" + address + ":" + phone.port + "/capture"; });
      phoneAddress = urls[0] || "";
      phoneInfo.textContent = "Send to " + urls.join(" or ") + (phoneToken ? ". Token: " + phoneToken + " (shown once; header X-Token)." : ". The token is set; make a new one to see it again.");
    }

    var browserInfo = $("#browser-info"), browserCreate = $("#browser-create"), browserOff = $("#browser-off");
    var browserCopy = $("#browser-copy");
    var bookmarklet = "";

    // Builds the bookmarklet: it saves the page through an image request and shows a toast on the page (the image's width
    // says saved or known). When that fails it copies the link, so it survives Hyperbridge not running, then opens a
    // small window that saves it or says why it could not.
    function makeBookmarklet(token, port) {
      var toastStyle = "position:fixed;z-index:2147483647;right:16px;bottom:16px;max-width:320px;padding:10px 14px;" +
        "border-radius:8px;background:rgb(29,29,31);color:rgb(255,255,255);font:14px system-ui,sans-serif;box-shadow:0 4px 16px rgba(0,0,0,.3)";
      return "javascript:(function(){var h=location.href,b='http://127.0.0.1:" + port + "/save?t=" + encodeURIComponent(token) +
        "&u='+encodeURIComponent(h);" +
        "function s(m,t){var d=document.createElement('div');d.textContent=m;d.style.cssText='" + toastStyle + "';" +
        "document.body.appendChild(d);setTimeout(function(){d.remove();},t);}" +
        "function c(){var a=document.createElement('textarea');a.value=h;a.style.cssText='position:fixed;opacity:0';" +
        "document.body.appendChild(a);a.select();var k=false;try{k=document.execCommand('copy');}catch(e){}a.remove();return k;}" +
        "function f(k){s(k?'Link copied. If Hyperbridge is not running, paste it in later.':'Could not reach Hyperbridge.',6000);" +
        "window.open(b,'hyperbridge','width=420,height=180');}" +
        "var i=new Image();i.onload=function(){s(i.naturalWidth>1?'Already in Hyperbridge':'Saved to Hyperbridge',2500);};" +
        "i.onerror=function(){var p=navigator.clipboard&&navigator.clipboard.writeText?navigator.clipboard.writeText(h)" +
        ".then(function(){return true;},c):Promise.resolve(c());p.then(f);};i.src=b+'&f=img';})();";
    }

    // Shows the bookmarklet state; the bookmarklet itself can be copied only right after it is created.
    function paintBrowser(browser) {
      var enabled = !!(browser && browser.enabled);
      browserCreate.textContent = enabled ? "New bookmarklet" : "Create bookmarklet";
      browserOff.hidden = !enabled;
      browserInfo.hidden = !enabled;
      if (!enabled) bookmarklet = "";
      browserCopy.hidden = !bookmarklet;
      browserInfo.textContent = !enabled ? "" : bookmarklet
        ? "Copy it now; it is shown once. Making a new one stops the old one working."
        : "A bookmarklet is set; make a new one to copy it again.";
    }

    function paint(status) {
      paintPhone(status.phone);
      paintBrowser(status.browser);
      var pairing = status.pairing_seconds > 0;
      pairStart.hidden = pairing;
      pairStop.hidden = !pairing;
      info.hidden = !pairing;
      info.textContent = pairing ? "Enter code " + status.code + " on the other machine. Closes in " + Math.floor(status.pairing_seconds / 60) + ":" + pad(status.pairing_seconds % 60) + "." : "";
      var active = document.activeElement;
      if (active && list.contains(active) && active.tagName === "INPUT") return;
      list.textContent = "";
      status.machines.forEach(function (machine) { list.appendChild(row(machine)); });
    }

    function poll() {
      var bridge = api();
      if (!bridge || !bridge.sync_status) return;
      Promise.resolve(bridge.sync_status()).then(function (status) {
        if (!status || status.status !== "ok") return;
        if (lastReceived !== null && status.received > lastReceived) document.dispatchEvent(new CustomEvent("hyperbridge:changed"));
        lastReceived = status.received;
        paint(status);
      }).catch(function () {});
    }

    pairStart.addEventListener("click", function () {
      var bridge = api();
      if (!bridge || !bridge.start_pairing) return;
      Promise.resolve(bridge.start_pairing()).then(function (result) {
        if (!result || result.status !== "ok") toast("error", (result && result.error) || "Could not open pairing.");
        poll();
      });
    });
    phoneCreate.addEventListener("click", function () {
      var bridge = api();
      if (!bridge || !bridge.new_phone_token) return;
      Promise.resolve(bridge.new_phone_token()).then(function (result) {
        if (!result || result.status !== "ok") { toast("error", (result && result.error) || "Could not create the phone token."); return; }
        phoneToken = result.token;
        poll();
      });
    });
    phoneCopyToken.addEventListener("click", function () { if (phoneToken) copyText(phoneToken, "Token"); });
    phoneCopyAddress.addEventListener("click", function () { if (phoneAddress) copyText(phoneAddress, "Address"); });
    phoneOff.addEventListener("click", function () {
      var bridge = api();
      if (bridge && bridge.clear_phone_token) Promise.resolve(bridge.clear_phone_token()).then(function () { phoneToken = ""; poll(); });
    });
    browserCreate.addEventListener("click", function () {
      var bridge = api();
      if (!bridge || !bridge.new_browser_token) return;
      Promise.resolve(bridge.new_browser_token()).then(function (result) {
        if (!result || result.status !== "ok") { toast("error", (result && result.error) || "Could not create the bookmarklet."); return; }
        bookmarklet = makeBookmarklet(result.token, result.port);
        copyText(bookmarklet, "Bookmarklet");
        poll();
      });
    });
    browserCopy.addEventListener("click", function () { if (bookmarklet) copyText(bookmarklet, "Bookmarklet"); });
    browserOff.addEventListener("click", function () {
      var bridge = api();
      if (bridge && bridge.clear_browser_token) Promise.resolve(bridge.clear_browser_token()).then(function () { bookmarklet = ""; poll(); });
    });
    pairStop.addEventListener("click", function () {
      var bridge = api();
      if (bridge && bridge.stop_pairing) Promise.resolve(bridge.stop_pairing()).then(poll);
    });

    return {
      start: function () { if (timer) return; poll(); timer = setInterval(poll, 3000); },
      stop: function () { if (timer) { clearInterval(timer); timer = null; } }
    };
  }

  var syncPoller = null;
  var syncOverlay = { local: false, remote: false, preview: false };

  // Shows the full-screen sync overlay while this machine starts a sync or another machine is syncing with it.
  function paintSyncOverlay() {
    var overlay = $("#sync-overlay");
    if (overlay) overlay.hidden = !(syncOverlay.local || syncOverlay.remote || syncOverlay.preview);
  }

  // Announces links that arrived from a phone or another machine; the first reading only sets the baseline.
  var seenArrivals = null;
  function showArrivals(arrivals) {
    if (!arrivals) return;
    var previous = seenArrivals;
    seenArrivals = { added: arrivals.added, changed: arrivals.changed };
    if (!previous) return;
    if (arrivals.changed > previous.changed) document.dispatchEvent(new CustomEvent("hyperbridge:changed"));
    var added = arrivals.added - previous.added;
    if (added > 0) {
      var from = arrivals.source === "phone" ? "your phone" : arrivals.source === "browser" ? "your browser" : arrivals.source || "another machine";
      toast("success", (added === 1 ? "1 new entry" : added + " new entries") + " from " + from + ".");
    }
  }

  function watchSyncActivity() {
    setInterval(function () {
      var bridge = api();
      if (!bridge || !bridge.sync_busy) return;
      Promise.resolve(bridge.sync_busy()).then(function (state) {
        syncOverlay.remote = !!(state && state.syncing);
        paintSyncOverlay();
        showArrivals(state && state.arrivals);
      }).catch(function () {});
    }, 1500);
  }

  function isOpen() { return library.hasAttribute("data-settings"); }

  // Shows one settings section at a time, remembers the choice, and moves between tabs with the arrow keys.
  function initTabs() {
    var tabs = Array.prototype.slice.call(view.querySelectorAll(".settings-tab"));
    if (!tabs.length) return;
    function show(name, focus) {
      var known = tabs.some(function (tab) { return tab.getAttribute("data-tab") === name; });
      if (!known) name = tabs[0].getAttribute("data-tab");
      tabs.forEach(function (tab) {
        var on = tab.getAttribute("data-tab") === name;
        tab.classList.toggle("nav-tab-active", on);
        tab.setAttribute("aria-selected", on ? "true" : "false");
        tab.tabIndex = on ? 0 : -1;
        $("#settings-tab-" + tab.getAttribute("data-tab")).hidden = !on;
        if (on && focus) tab.focus();
      });
      try { localStorage.setItem("hyperbridge-settings-tab", name); } catch (err) { /* ignore */ }
    }
    tabs.forEach(function (tab, index) {
      tab.addEventListener("click", function () { show(tab.getAttribute("data-tab")); });
      tab.addEventListener("keydown", function (event) {
        var step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
        if (!step) return;
        event.preventDefault();
        show(tabs[(index + step + tabs.length) % tabs.length].getAttribute("data-tab"), true);
      });
    });
    var saved = "";
    try { saved = localStorage.getItem("hyperbridge-settings-tab") || ""; } catch (err) { saved = ""; }
    show(saved);
  }

  function setOpen(open) {
    if (open === isOpen()) return;
    var apply = function () {
      if (open) library.setAttribute("data-settings", "true");
      else library.removeAttribute("data-settings");
      view.hidden = !open;
      opener.setAttribute("aria-pressed", open ? "true" : "false");
      opener.toggleAttribute("data-active", open);
      if (open) load();
      if (syncPoller) { if (open) syncPoller.start(); else syncPoller.stop(); }
    };
    if (window.hbNavigate) window.hbNavigate(apply);
    else apply();
  }

  function init() {
    view = $("#settings-view");
    if (!view) return;
    list = $("#settings-list");
    initTabs();
    followList = $("#follow-list");
    followInput = $("#follow-input");
    $("#follow-filter").addEventListener("input", function () { followShown = FOLLOW_PAGE; renderFollowed(); });
    $("#follow-more").addEventListener("click", function () { followShown += FOLLOW_PAGE; renderFollowed(); });
    followError = $("#follow-error");
    $("#follow-form").addEventListener("submit", follow);
    followInput.addEventListener("input", function () { showFollowError(""); });
    $("#library-export").addEventListener("click", function () {
      transfer("export_library", "Choose where to save the library.", function (result) {
        toast("success", "Exported " + entries(result.entries) + ".");
      });
    });
    $("#library-import").addEventListener("click", function () {
      transfer("import_library", "Choose a library file to import.", function (result) {
        toast("success", "Imported " + entries(result.added) + (result.skipped ? ", skipped " + result.skipped + " already here." : "."));
        document.dispatchEvent(new CustomEvent("hyperbridge:changed"));
      });
    });
    initShare();
    initStorage();
    initFailed();
    buildDefaults();
    syncPoller = initSync();
    watchSyncActivity();
    library = $("#library");
    opener = $("#sets-settings");
    opener.addEventListener("click", function () { setOpen(!isOpen()); });
    $("#settings-close").addEventListener("click", function () { setOpen(false); });
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !isOpen() || $("#app").inert) return;
      var tag = event.target && event.target.tagName;
      if (tag === "INPUT") { event.target.blur(); return; }
      setOpen(false);
    });
    // Debug: Ctrl+Shift+S toggles the sync overlay without syncing; Escape also dismisses the preview.
    document.addEventListener("keydown", function (event) {
      var toggle = String(event.key).toLowerCase() === "s" && (event.ctrlKey || event.metaKey) && event.shiftKey && !event.altKey;
      var dismiss = event.key === "Escape" && syncOverlay.preview;
      if ((!toggle && !dismiss) || event.repeat) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      syncOverlay.preview = toggle ? !syncOverlay.preview : false;
      paintSyncOverlay();
    }, true);
    document.addEventListener("hyperbridge:filter", function () { setOpen(false); });
    document.addEventListener("hyperbridge:feed", function () { setOpen(false); });
    document.addEventListener("hyperbridge:latest", function () { setOpen(false); });
    document.addEventListener("hyperbridge:sets", function () { setOpen(false); });
  }

  init();
})();
