/* === Hyperbridge: screensaver === */
(function () {
  "use strict";

  var saver = window.__screensaver;
  if (!saver) return;

  // Pushes the saved screensaver defaults into the shared HyperKit engine.
  function apply(values) {
    var pick = function (key, fallback) { return Object.prototype.hasOwnProperty.call(values, key) ? values[key] : fallback; };
    saver.setMode("glyph-chase");
    saver.setChaseHue(pick("screensaver_hue", "morph"));
    saver.setChaseBase(pick("screensaver_base", "black"));
    saver.setChaseMirror(!!pick("screensaver_mirror", true));
    saver.setIdleTimeout(Number(pick("screensaver_idle", 10)) * 60000);
  }

  apply({
    screensaver_hue: window.hbDefault("screensaver_hue", "morph"),
    screensaver_base: window.hbDefault("screensaver_base", "black"),
    screensaver_mirror: window.hbDefault("screensaver_mirror", true),
    screensaver_idle: window.hbDefault("screensaver_idle", 10)
  });

  document.addEventListener("hyperbridge:defaults", function (event) { apply(event.detail || {}); });

  var start = document.getElementById("screensaver-start");
  if (start) start.addEventListener("click", function () { saver.activate("glyph-chase"); });
})();
