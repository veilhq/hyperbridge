  var DISCARD_ICON = '<svg class="icon-glyph" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>';

  var SAVED_ICON = '<svg class="icon-glyph" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>';

  // Glows a card red with an x (or in the success color with a check when saved), then collapses it; resolves when the card is gone.
  function playDiscardCard(card, saved) {
    return new Promise(function (resolve) {
      var mark = makeEl("span", saved ? "library-discard-mark library-saved-mark" : "library-discard-mark");
      mark.innerHTML = saved ? SAVED_ICON : DISCARD_ICON;
      card.appendChild(mark);
      card.classList.add("library-card-discarding");
      if (getComputedStyle(mark).animationName === "none") { resolve(); return; }
      mark.addEventListener("animationend", function () {
        card.style.height = card.offsetHeight + "px";
        void card.offsetHeight;
        card.classList.add("library-card-collapse");
        card.style.height = "0px";
        if (parseFloat(getComputedStyle(card).transitionDuration) === 0) { resolve(); return; }
        card.addEventListener("transitionend", function (event) { if (event.propertyName === "height") resolve(); });
      });
    });
  }

  function playDiscard(ids, saved) {
    var cards = ids.map(function (id) { return grid.querySelector('[data-id="' + id + '"]'); }).filter(Boolean);
    return Promise.all(cards.map(function (card) { return playDiscardCard(card, saved); }));
  }

  function afterDiscard() {
    load(true);
    refreshStats();
    changed();
  }

  function discard(entry) {
    var bridge = api();
    Promise.resolve(bridge.discard_entry(entry.id)).then(function (ok) {
      if (ok) {
        toast("success", "Discarded " + (entry.title || entry.domain || "entry") + ".");
        playDiscard([entry.id]).then(afterDiscard);
      } else {
        toast("error", "Could not discard.");
      }
    }).catch(function () { toast("error", "Could not discard."); });
  }

  // Selection: Ctrl/Cmd-click toggles, Shift-click selects a range, and any click toggles while a selection exists.
  function paintSelection() {
    grid.querySelectorAll(".library-card").forEach(function (card) {
      if (selected.has(Number(card.getAttribute("data-id")))) card.setAttribute("data-selected", "true");
      else card.removeAttribute("data-selected");
    });
    $("#select-bar").hidden = !selected.size;
    $("#select-count").textContent = selected.size + " selected";
    var picking = !!candidates;
    $("#sel-accept").hidden = !picking;
    $("#sel-remove").hidden = picking || !state.setId;
    var feedMode = picking && candidates.feed;
    $("#sel-add").hidden = (picking && !feedMode && !candidates.trail) || !setsCache.length;
    $("#sel-tag").hidden = picking;
    refreshTagCounts();
    $("#sel-save").hidden = picking;
    $("#sel-recapture").hidden = picking;
    $("#sel-discard").hidden = picking && !feedMode;
    $("#sel-follow").hidden = !feedMode || !followableIn(selectedIds()).length;
  }

  function clearSelection() {
    if (!selected.size) return;
    selected.clear();
    anchorId = null;
    paintSelection();
  }

  function toggleSelected(id) {
    if (selected.has(id)) selected.delete(id);
    else selected.add(id);
    anchorId = id;
    paintSelection();
  }

  function visibleIds() {
    if (candidates) return candidates.candidates.map(function (item, index) { return index; });
    return state.entries.map(function (entry) { return entry.id; });
  }

  function selectRange(id) {
    var ids = visibleIds();
    var from = ids.indexOf(anchorId);
    var to = ids.indexOf(id);
    if (from < 0 || to < 0) {
      toggleSelected(id);
      return;
    }
    ids.slice(Math.min(from, to), Math.max(from, to) + 1).forEach(function (item) { selected.add(item); });
    paintSelection();
  }

  function onCardClick(event, id) {
    if (event.shiftKey && anchorId !== null) selectRange(id);
    else if (event.shiftKey || event.ctrlKey || event.metaKey || selected.size) toggleSelected(id);
    else document.dispatchEvent(new CustomEvent("hyperbridge:open", { detail: { id: id } }));
  }

  function selectedIds() { return Array.from(selected); }

  // Sends the selected ids in one bridge call and reports the result; a failed call counts as none done.
  function bulk(call, done) {
    var ids = selectedIds();
    return Promise.resolve(call(ids)).catch(function () { return null; }).then(function (result) {
      done(result, ids);
    });
  }

  function bulkPlace(item) {
    var bridge = api();
    bulk(function (ids) { return bridge.place_entries(ids, item.id); }, function (count, ids) {
      var ok = count || 0;
      toast(ok === ids.length ? "success" : "error", ok === ids.length ? "Placed " + ok + "." : "Placed " + ok + " of " + ids.length + ".");
      changed();
    });
  }

  // How many of the selected entries carry each tag, so the tag menu can mark each term all, some or none.
  var selectionTagCounts = {};
  var tagCountTicket = 0;

  function refreshTagCounts() {
    var bridge = api();
    var mine = ++tagCountTicket;
    if (!selected.size || candidates || !bridge || !bridge.tag_counts) { selectionTagCounts = {}; return; }
    Promise.resolve(bridge.tag_counts(selectedIds())).then(function (counts) {
      if (mine === tagCountTicket) selectionTagCounts = counts || {};
    }).catch(function () {});
  }

  function bulkRemove() {
    var bridge = api();
    var setId = state.setId;
    if (!setId) return;
    bulk(function (ids) { return bridge.remove_entries(ids, setId); }, function (count) {
      toast("success", "Removed " + (count || 0) + ".");
      clearSelection();
      load(true);
      changed();
    });
  }

  function bulkSave() {
    var bridge = api();
    Promise.resolve(bridge.save_entries_assets(selectedIds())).then(reportSave).catch(function () { toast("error", "Could not save images."); });
  }

  // Fetches the selected link entries again so their images are saved at full size; they show as capturing until done.
  function bulkRecapture() {
    var bridge = api();
    Promise.resolve(bridge.recapture_entries(selectedIds())).then(function (count) {
      toast(count ? "success" : "error", count ? "Re-capturing " + count + (count === 1 ? " entry." : " entries.") : "Nothing to re-capture. Pasted and dropped images have no source link.");
      clearSelection();
      load(true);
    }).catch(function () { toast("error", "Could not re-capture."); });
  }

  function bulkDiscard() {
    if (candidates && candidates.feed) { dismissFeed(); return; }
    var bridge = api();
    bulk(function (ids) { return bridge.discard_entries(ids); }, function (gone, ids) {
      gone = gone || [];
      var all = gone.length === ids.length;
      toast(all ? "success" : "error", all ? "Discarded " + gone.length + "." : "Discarded " + gone.length + " of " + ids.length + ".");
      clearSelection();
      playDiscard(gone).then(afterDiscard);
    });
  }

  // A set's menu label; a subset reads as "Parent / Subset".
  function setLabel(item) {
    var parent = item.parent_id && setsCache.filter(function (other) { return other.id === item.parent_id; })[0];
    return escapeHtml(parent ? parent.name + " / " + item.name : item.name);
  }

  // Moves entries within the open set's family: to a subset, or back to the parent's Unsorted.
  function moveMenuItem(ids) {
    var open = setsCache.filter(function (item) { return item.id === state.setId; })[0];
    if (!open) return null;
    var rootId = open.parent_id || open.id;
    var family = setsCache.filter(function (item) { return item.parent_id === rootId; });
    if (!family.length) return null;
    var targets = [{ id: rootId, label: "Unsorted" }].concat(family.map(function (item) { return { id: item.id, label: escapeHtml(item.name) }; }));
    return { label: "Move to", children: targets.filter(function (target) { return target.id !== open.id || state.unsorted; }).map(function (target) {
      return { label: target.label, action: function () {
        var bridge = api();
        Promise.resolve(bridge.move_entries(ids, target.id)).catch(function () { return 0; }).then(function (count) {
          toast(count ? "success" : "error", count ? "Moved " + count + "." : "Could not move.");
          clearSelection();
          load(true);
          changed();
        });
      } };
    }) };
  }

  function setMenuItems() {
    return setsCache.map(function (item) {
      return { label: setLabel(item), action: function () {
        if (candidates && candidates.trail) acceptTrail(item.id);
        else if (candidates && candidates.feed) acceptFeed(item.id);
        else bulkPlace(item);
      } };
    });
  }

  function tagMenuItems() {
    return window.HbTagPick ? window.HbTagPick.items(tagsCache, selectionTagCounts, selectedIds(), refreshTagCounts) : [];
  }

  function bulkMenuItems() {
    var items = [];
    if (setsCache.length) items.push({ label: "Add to set", children: setMenuItems() });
    var board = window.HbBoards && window.HbBoards.menuItem(selectedIds(), clearSelection);
    if (board) items.push(board);
    if (window.HbTagPick) items.push({ label: "Tags", children: tagMenuItems() });
    var move = moveMenuItem(selectedIds());
    if (move) items.push(move);
    if (state.setId) items.push({ label: "Remove from set", action: bulkRemove });
    items.push({ label: "Download", action: bulkSave });
    items.push({ label: "Re-capture at full size", action: bulkRecapture });
    items.push({ separator: true });
    items.push({ label: "Discard " + selected.size, action: bulkDiscard });
    return items;
  }

  // Opens the add-to-set or tag menu beside the button that was clicked.
  function openSetMenu(event) {
    event.stopPropagation();
    if (!window.HvContextMenu) return;
    var button = event.currentTarget;
    window.HvContextMenu.openFor(button, button.id === "sel-tag" ? tagMenuItems() : setMenuItems());
  }

  function setupSelection() {
    $("#sel-accept").addEventListener("click", acceptCandidates);
    $("#sel-add").addEventListener("click", openSetMenu);
    $("#sel-tag").addEventListener("click", openSetMenu);
    $("#sel-remove").addEventListener("click", bulkRemove);
    $("#sel-save").addEventListener("click", bulkSave);
    $("#sel-recapture").addEventListener("click", bulkRecapture);
    $("#sel-discard").addEventListener("click", bulkDiscard);
    $("#sel-follow").addEventListener("click", function () { followChannels(followableIn(selectedIds())); });
    $("#sel-clear").addEventListener("click", clearSelection);
    document.addEventListener("hyperbridge:tags", loadTags);
    document.addEventListener("keydown", function (event) {
      if ($("#app").inert) return;
      var tag = event.target && event.target.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (!event.ctrlKey && !event.metaKey && !event.altKey && (event.key === "+" || event.key === "=")) {
        zoomColumns(1);
      } else if (!event.ctrlKey && !event.metaKey && !event.altKey && (event.key === "-" || event.key === "_")) {
        zoomColumns(-1);
      } else if (event.key === "Escape") {
        if (selected.size) clearSelection();
        else if (trail) exitTrail();
        else if (candidates && candidates.feed) $("#sets-all").click();
        else if (candidates) navigate(leaveCandidates);
        else if (finding) setFinding(false);
      } else if ((event.ctrlKey || event.metaKey) && (event.key === "a" || event.key === "A")) {
        event.preventDefault();
        visibleIds().forEach(function (id) { selected.add(id); });
        paintSelection();
      }
    });
  }

  // Right-click menu for a grid card.
  function setupMenu() {
    if (!window.HvContextMenu) return;
    window.HvContextMenu.register(".library-card[data-id]", function (card) {
      var id = Number(card.getAttribute("data-id"));
      if (candidates && candidates.trail) {
        var tile = candidates.candidates[id];
        if (!tile) return [];
        var trailItems = [{ label: "Follow the trail", action: function () { trailFrom(id); } }];
        var known = tile.entryId || tile.known_entry_id;
        if (known) trailItems.unshift({ label: "Open", action: function () { document.dispatchEvent(new CustomEvent("hyperbridge:open", { detail: { id: known } })); } });
        return trailItems;
      }
      if (candidates && candidates.feed) {
        var many = selected.size > 1 && selected.has(id);
        var channels = followableIn(many ? selectedIds() : [id]);
        var feedItems = [];
        var picked = candidates.candidates[id];
        if (!many && picked && picked.feedId) {
          feedItems.push({ label: "Follow the trail", action: function () {
            document.dispatchEvent(new CustomEvent("hyperbridge:trail", { detail: { feed: picked.feedId, item: {
              url: picked.url, thumb: picked.thumb, title: picked.title, creator: picked.creator, known_entry_id: picked.known_entry_id } } }));
          } });
        }
        if (channels.length) {
          var label = channels.length === 1 ? "Add " + escapeHtml(channels[0].label) + " to sources" : "Add " + channels.length + " channels to sources";
          feedItems.push({ label: label, action: function () { followChannels(channels); } });
        }
        return feedItems;
      }
      var entry = state.entries.find(function (item) { return item.id === id; });
      var bridge = api();
      if (!entry || !bridge) return [];
      if (selected.size > 1 && selected.has(id)) return bulkMenuItems();
      var items = [
        { label: "Open", action: function () { document.dispatchEvent(new CustomEvent("hyperbridge:open", { detail: { id: id } })); } },
        { label: "Follow the trail", action: function () { document.dispatchEvent(new CustomEvent("hyperbridge:trail", { detail: { entry: id } })); } },
        { label: "Open source", action: function () { openSource(id); } },
        { label: "Download", action: function () {
          Promise.resolve(bridge.save_entry_assets(id)).then(reportSave).catch(function () { toast("error", "Could not save images."); });
        } },
      ];
      if (setsCache.length) {
        items.push({
          label: "Add to set",
          children: setsCache.map(function (item) {
            return { label: setLabel(item), action: function () { placeIn(id, item); } };
          }),
        });
      }
      var board = window.HbBoards && window.HbBoards.menuItem([id]);
      if (board) items.push(board);
      if (state.setId) {
        var shown = setsCache.filter(function (item) { return item.id === state.setId; })[0];
        if (shown && shown.cover_entry_id !== id && bridge.set_cover) {
          items.push({ label: "Make set cover", action: function () {
            Promise.resolve(bridge.set_cover(state.setId, id)).then(function (ok) {
              if (!ok) { toast("error", "Could not change the cover."); return; }
              toast("success", "Set as cover.");
              changed();
            }).catch(function () { toast("error", "Could not change the cover."); });
          } });
        }
        var moveOne = moveMenuItem([id]);
        if (moveOne) items.push(moveOne);
        items.push({ label: "Remove from set", action: function () {
          Promise.resolve(bridge.remove_entries([id], state.setId)).then(function () { load(true); changed(); });
        } });
      }
      items.push({ separator: true });
      items.push({ label: "Discard", action: function () { discard(entry); } });
      return items;
    });
  }
