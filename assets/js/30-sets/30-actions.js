
/* === Hyperbridge: sets - create, edit, pin, delete and menus === */
function stopEditing() {
  editing = null;
  renderAll();
}

function startNew() {
  navigateIf(!browsing || settingsOpen(), function () {
    openBrowse();
    editing = "new";
    renderCards();
    var form = cardsEl.querySelector("form");
    if (form) form.scrollIntoView({ block: "nearest" });
  });
}

function startEdit(id) {
  navigateIf(!browsing || settingsOpen(), function () {
    openBrowse();
    editing = id;
    renderCards();
  });
}

// Opens a set and turns its header into the edit form, so it is edited where it is shown.
function startHeadEdit(id) {
  var item = setById(id);
  if (!item) return;
  navigateIf(id !== selectedId || feedOpen || browsing || settingsOpen(), function () {
    select(id);
    var form = $("#set-head-form");
    form.setAttribute("data-form", id);
    form.elements.name.placeholder = "Set name";
    form.elements.name.value = item.name;
    form.elements.description.value = item.description || "";
    form.elements.tags.value = (item.tags || []).join(", ");
    headEditing = true;
    renderHead();
    form.elements.name.focus();
    form.elements.name.select();
  });
}

// Opens a top-level set and turns its header into an empty form for a new subset of it.
function startSubsetNew(rootId) {
  navigateIf(familyRoot(selectedSet()) !== setById(rootId) || feedOpen || browsing || settingsOpen(), function () {
    if (familyRoot(selectedSet()) !== setById(rootId)) select(rootId);
    var form = $("#set-head-form");
    form.setAttribute("data-form", "sub:" + rootId);
    form.reset();
    form.elements.name.placeholder = "Subset name";
    headEditing = true;
    renderHead();
    form.elements.name.focus();
  });
}

function stopHeadEdit() {
  headEditing = false;
  renderHead();
  $("#set-head-edit").focus();
}

// Saves the open card form as a new set or as an edit of the one it belongs to.
function saveForm(form) {
  var bridge = api();
  var name = form.elements.name.value.trim();
  var description = form.elements.description.value.trim();
  var tags = form.elements.tags.value;
  if (!bridge || !name) {
    toast("error", "Name the set.");
    return;
  }
  var target = form.getAttribute("data-form");
  var parentId = target.indexOf("sub:") === 0 ? Number(target.slice(4)) : null;
  var creating = target === "new" || parentId !== null;
  var call = creating ? bridge.create_set(name, description, tags, parentId) : bridge.rename_set(Number(target), name, description, tags);
  Promise.resolve(call).then(function (result) {
    if (!result || !result.ok) {
      toast("error", result && result.error ? result.error : "Could not save.");
      return;
    }
    editing = null;
    headEditing = false;
    toast("success", creating ? "Created." : "Updated.");
    return refresh();
  }).catch(function () { toast("error", "Could not save."); });
}

function togglePin(id) {
  var bridge = api();
  var item = setById(id);
  if (!bridge || !item) return;
  Promise.resolve(bridge.pin_set(id, !item.pinned)).then(function (ok) {
    if (!ok) return;
    toast("success", item.pinned ? "Unpinned." : "Pinned to tabs.");
    return refresh();
  }).catch(function () { toast("error", "Could not pin."); });
}

// Drops a set's chosen cover so its newest image is the cover again.
function resetCover(id) {
  var bridge = api();
  if (!bridge || !bridge.set_cover) return;
  Promise.resolve(bridge.set_cover(id, null)).then(function (ok) {
    if (!ok) { toast("error", "Could not change the cover."); return; }
    toast("success", "Cover set back to the newest image.");
    announce("hyperbridge:changed");
  }).catch(function () { toast("error", "Could not change the cover."); });
}

// Deletes a set; its entries stay in the library.
function deleteSet(item) {
  var bridge = api();
  if (!bridge) return;
  armedId = null;
  Promise.resolve(bridge.delete_set(item.id)).then(function (ok) {
    if (!ok) {
      toast("error", "Could not delete.");
      return;
    }
    toast("success", "Deleted " + item.name + ".");
    return refresh();
  }).catch(function () { toast("error", "Could not delete."); });
}

// The card's delete button asks twice: the first click arms it for a moment.
function confirmDelete(id) {
  var item = setById(id);
  if (!item) return;
  if (armedId === id) {
    clearTimeout(armTimer);
    deleteSet(item);
    return;
  }
  armedId = id;
  clearTimeout(armTimer);
  armTimer = setTimeout(function () {
    armedId = null;
    if (editing === null) renderCards();
  }, ARM_MS);
  renderCards();
  toast("info", "Click again to delete.");
}

// Opens a set and shows the feed images most like it.
function findSimilar(id) {
  var item = setById(id);
  if (!item) return;
  navigate(function () {
    select(item.id);
    announce("hyperbridge:similar", { id: item.id, name: item.name });
  });
}

// Right-click menus: card and tab actions, and New set anywhere in the strip or the view.
function setupMenus() {
  if (!window.HvContextMenu) return;
  var fresh = { label: "New set", action: startNew };
  function itemFor(element) {
    return setById(Number(element.getAttribute("data-set")));
  }
  window.HvContextMenu.register(".poster-card[data-set]", function (card) {
    var item = itemFor(card);
    if (!item) return [];
    var items = [
      { label: "Open", action: function () { select(item.id); } },
      { label: "Find similar", action: function () { findSimilar(item.id); } },
      { label: item.pinned ? "Unpin from tabs" : "Pin to tabs", action: function () { togglePin(item.id); } },
      { label: "Edit", action: function () { startEdit(item.id); } },
      { label: "New subset", action: function () { startSubsetNew(item.id); } },
    ];
    if (item.cover_entry_id) items.push({ label: "Use newest image as cover", action: function () { resetCover(item.id); } });
    return items.concat([
      { label: "Delete", action: function () { deleteSet(item); } },
      { separator: true },
      fresh,
    ]);
  });
  window.HvContextMenu.register(".sets-tab[data-set]", function (tab) {
    var item = itemFor(tab);
    if (!item) return [];
    return [
      { label: "Find similar", action: function () { findSimilar(item.id); } },
      { label: item.pinned ? "Unpin from tabs" : "Pin to tabs", action: function () { togglePin(item.id); } },
      { label: "Edit", action: function () { startHeadEdit(item.id); } },
      { label: "Delete", action: function () { deleteSet(item); } },
      { separator: true },
      fresh,
    ];
  });
  window.HvContextMenu.register("#set-head", function () {
    var item = selectedSet();
    if (!item || headEditing) return [];
    return [
      { label: "Edit", action: function () { startHeadEdit(item.id); } },
      { label: "New subset", action: function () { startSubsetNew(familyRoot(item).id); } },
      { label: "Find similar", action: function () { findSimilar(item.id); } },
      { label: item.pinned ? "Unpin from tabs" : "Pin to tabs", action: function () { togglePin(item.id); } },
      { label: "Delete", action: function () { deleteSet(item); } },
    ];
  });
  window.HvContextMenu.register("#sets-rail", function () { return [fresh]; });
  window.HvContextMenu.register("#sets-view", function () { return [fresh]; });
}
