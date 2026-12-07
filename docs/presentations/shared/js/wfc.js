/*
 * Browser helper for WFC presentations. The build adds it to every rendered presentation
 * just before </body>, after the Reveal.js initialisation. No dependencies, no network.
 *
 * Terminal and Git-history blocks keep fixed-pitch text on one line each (no wrapping).
 * This helper reduces the font size of a block whose widest line does not fit, so that
 * terminal output and ASCII art always fit the slide without being re-flowed. The
 * character-grid layout (`.terminal.frame`) is already sized by the theme for 100 columns;
 * the helper only steps in when a line is wider than the available width.
 */
(function () {
  "use strict";

  var SELECTOR = ".reveal .terminal pre, .reveal .git-log pre";
  var MINIMUM_SCALE = 0.45;

  function fit(block) {
    // Only visible blocks can be measured (hidden slides have display: none).
    if (block.clientWidth === 0) {
      return;
    }
    block.style.fontSize = "";
    var available = block.clientWidth;
    var style = window.getComputedStyle(block);
    available -= parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
    var wanted = block.scrollWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    if (wanted > available && wanted > 0) {
      var scale = Math.max(MINIMUM_SCALE, available / wanted);
      block.style.fontSize = parseFloat(style.fontSize) * scale + "px";
    }
  }

  function fitAll() {
    var blocks = document.querySelectorAll(SELECTOR);
    for (var index = 0; index < blocks.length; index += 1) {
      fit(blocks[index]);
    }
  }

  function start() {
    fitAll();
    if (window.Reveal && typeof window.Reveal.on === "function") {
      window.Reveal.on("slidechanged", fitAll);
      window.Reveal.on("resize", fitAll);
      window.Reveal.on("fragmentshown", fitAll);
    }
  }

  if (window.Reveal && typeof window.Reveal.isReady === "function" && !window.Reveal.isReady()) {
    window.Reveal.on("ready", start);
  } else {
    start();
  }
  window.addEventListener("load", fitAll);
})();
