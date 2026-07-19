(function () {
  function bindRightClickSelection() {
    var graph = document.getElementById("mapa-setores");
    if (!graph) {
      return;
    }

    var plot = graph.querySelector(".js-plotly-plot");
    if (!plot || plot.__rightClickBound) {
      return;
    }

    plot.__rightClickBound = true;
    plot.__lastHoverPoint = null;

    if (typeof plot.on === "function") {
      plot.on("plotly_hover", function (ev) {
        if (ev && ev.points && ev.points.length > 0) {
          plot.__lastHoverPoint = ev.points[0];
        }
      });
    }

    plot.addEventListener("contextmenu", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();

      if (!plot.__lastHoverPoint || typeof plot.emit !== "function") {
        return;
      }

      plot.emit("plotly_click", {
        points: [plot.__lastHoverPoint],
        event: ev,
      });
    });
  }

  window.setInterval(bindRightClickSelection, 800);
})();
