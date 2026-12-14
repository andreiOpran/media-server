// Adds the films, "More stats" and the unfinished films to the page. Their data comes through
// Homepage, from the hidden "Data" group in services.yaml.
async function homepageData(name) {
  const response = await fetch(`/api/services/proxy?group=Data&service=${name}&index=0`);
  if (!response.ok) throw new Error(`${name}: HTTP ${response.status}`);
  return response.json();
}

function element(tag, className, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), { className, ...properties });
  node.append(...children);
  return node;
}

// "1 h 46 min", from the 100 ns ticks Jellyfin counts in.
function duration(ticks) {
  const minutes = Math.round((ticks ?? 0) / 600000000);
  const hours = Math.floor(minutes / 60);
  return [hours && `${hours} h`, minutes % 60 && `${minutes % 60} min`].filter(Boolean).join(" ");
}

// Films at the top of the page. They take turns, newest first, until one is
// picked from the row of posters.
(() => {
  const CACHE = "films"; // last list, so the page doesn't jump while loading
  const EVERY = 10000; // ms each film stays
  const BROWSING = 30000; // ms to wait after someone looks through the posters
  const FADE = { duration: 900, easing: "ease-in-out" }; // same in custom.css

  // Same address as the Jellyfin link, so it works wherever that does.
  const link = document.querySelector('.service[data-name="Jellyfin"] a');
  if (!link) return;
  const jellyfin = new URL(link.href).origin;
  const calm = matchMedia("(prefers-reduced-motion: reduce)");

  const image = (film, type, width) =>
    `${jellyfin}/Items/${film.Id}/Images/${type}?maxWidth=${width}`;

  function facts(film) {
    return [film.ProductionYear, duration(film.RunTimeTicks)].filter(Boolean).join(", ");
  }

  // Waits for a picture, so films never change to a half-loaded one. Gives null
  // if it can't load.
  async function load(src) {
    // crossOrigin lets accentOf read the colours: Jellyfin has its own port.
    const picture = element("img", "", { crossOrigin: "anonymous", src, alt: "" });
    return picture.decode().then(() => picture, () => null);
  }

  // The strongest colour in a picture as a CSS colour, or null if it is close
  // to black and white. Works in OKLab, where equal steps look equal.
  function accentOf(picture) {
    const SIZE = 64;
    const canvas = element("canvas", "", { width: SIZE, height: SIZE });
    const context = canvas.getContext("2d", { willReadFrequently: true });
    let pixels;
    try {
      context.drawImage(picture, 0, 0, SIZE, SIZE);
      pixels = context.getImageData(0, 0, SIZE, SIZE).data;
    } catch {
      return null; // not loaded, or not readable
    }

    const linear = (byte) => (byte / 255 <= 0.04045 ? byte / 3294.6 : ((byte / 255 + 0.055) / 1.055) ** 2.4);
    const hues = Array.from({ length: 24 }, () => ({ weight: 0, a: 0, b: 0 }));
    let visible = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 3] < 128) continue;
      visible += 1;
      const [red, green, blue] = [linear(pixels[i]), linear(pixels[i + 1]), linear(pixels[i + 2])];
      const l = Math.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue);
      const m = Math.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue);
      const t = Math.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue);
      const a = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * t;
      const b = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * t;
      const chroma = Math.hypot(a, b);
      if (chroma < 0.04) continue;
      const hue = hues[Math.floor(((Math.atan2(b, a) / (2 * Math.PI) + 1) % 1) * hues.length)];
      hue.weight += chroma;
      hue.a += a * chroma;
      hue.b += b * chroma;
    }

    const best = hues.reduce((top, hue) => (hue.weight > top.weight ? hue : top));
    if (best.weight < visible * 0.01) return null;
    const a = best.a / best.weight;
    const b = best.b / best.weight;
    // Fixed lightness, so bars are easy to read whatever the film.
    const chroma = Math.min(Math.max(Math.hypot(a, b), 0.06), 0.17);
    const angle = ((Math.atan2(b, a) * 180) / Math.PI + 360) % 360;
    return `oklch(0.7 ${chroma.toFixed(3)} ${angle.toFixed(0)})`;
  }

  // Everything needed to show a film, loaded once and then kept.
  const ready = new Map();
  function prepare(film) {
    if (!ready.has(film.Id)) {
      const picture = film.BackdropImageTags?.length ? "Backdrop" : "Primary";
      const parts = Promise.all([
        load(image(film, picture, 1920)),
        film.ImageTags?.Logo ? load(image(film, "Logo", 1000)) : null,
      ]).then(([backdrop, logo]) => {
        if (logo) logo.alt = film.Name;
        return {
          backdrop: backdrop ?? element("div"),
          logo,
          accent: (logo && accentOf(logo)) ?? (backdrop && accentOf(backdrop)),
        };
      });
      ready.set(film.Id, parts);
    }
    return ready.get(film.Id);
  }

  let timer = null;

  function show(films) {
    clearTimeout(timer);
    document.querySelector("#films")?.remove();
    const header = document.querySelector("#information-widgets");
    if (!header) return;
    if (!films.length) {
      document.documentElement.style.removeProperty("--accent");
      header.before(
        element(
          "section",
          "empty",
          { id: "films" },
          element("h2", "", { textContent: "No films yet" }),
          element("p", "", {
            textContent: "Once Jellyfin has a film in its library, it shows up here.",
          }),
        ),
      );
      return;
    }

    const backdrops = element("div", "backdrops");
    const title = element("div", "title");
    const about = element("p", "facts");
    const watch = element("a", "watch", { textContent: "Watch" });
    const feature = element("div", "feature", {}, title, element("div", "line", {}, watch, about));
    const shelf = element("div", "shelf");
    const posters = films.map((film, index) => {
      const poster = element("button", "", { type: "button", title: film.Name, ariaLabel: film.Name });
      if (film.ImageTags?.Primary) {
        poster.append(element("img", "", { src: image(film, "Primary", 400), alt: "", loading: "lazy" }));
      } else {
        poster.textContent = film.Name;
      }
      poster.addEventListener("click", () => {
        cycling = false; // stays on the film you picked
        clearTimeout(timer);
        select(index);
      });
      return poster;
    });
    shelf.append(...posters);

    // Arrows for a mouse. The edges fade wherever there are more posters.
    const arrow = (side, label, step) => {
      const button = element("button", `arrow ${side}`, { type: "button", ariaLabel: label });
      button.addEventListener("click", () => {
        turn(BROWSING);
        shelf.scrollBy({
          left: step * shelf.clientWidth * 0.75,
          behavior: calm.matches ? "auto" : "smooth",
        });
      });
      return button;
    };
    const carousel = element(
      "div",
      films.length > 4 ? "carousel long" : "carousel",
      {},
      shelf,
      arrow("left", "Earlier posters", -1),
      arrow("right", "More posters", 1),
    );
    const edges = () => {
      const rest = shelf.scrollWidth - shelf.clientWidth - shelf.scrollLeft;
      carousel.classList.toggle("more-left", shelf.scrollLeft > 4);
      carousel.classList.toggle("more-right", rest > 4);
    };
    shelf.addEventListener("scroll", edges, { passive: true });
    new ResizeObserver(edges).observe(shelf);
    for (const type of ["wheel", "touchstart"]) {
      shelf.addEventListener(type, () => turn(BROWSING), { passive: true });
    }

    let cycling = films.length > 1 && !calm.matches;
    function turn(delay = EVERY) {
      clearTimeout(timer);
      if (!cycling) return;
      timer = setTimeout(() => {
        if (!document.hidden) select((current + 1) % films.length);
        turn();
      }, delay);
    }

    let current = -1;
    async function select(index) {
      if (index === current) return;
      current = index;
      const film = films[index];
      const { backdrop, logo, accent } = await prepare(film);
      if (current !== index) return; // another film was picked meanwhile

      // From here everything changes at once: marker, title, colour, picture.
      const first = !backdrops.children.length;
      const fade = { ...FADE, duration: first || calm.matches ? 0 : FADE.duration };

      posters.forEach((poster, i) => poster.setAttribute("aria-pressed", i === index));
      // Not scrollIntoView: that would also scroll the page.
      const poster = posters[index];
      shelf.scrollTo({
        left: poster.offsetLeft - (shelf.clientWidth - poster.offsetWidth) / 2,
        behavior: calm.matches ? "auto" : "smooth",
      });

      title.replaceChildren(logo ?? element("h2", "", { textContent: film.Name }));
      about.textContent = facts(film);
      watch.href = `${jellyfin}/web/#/details?id=${film.Id}`;
      watch.ariaLabel = `Watch ${film.Name} in Jellyfin`;
      feature.animate([{ opacity: 0 }, { opacity: 1 }], fade);

      const root = document.documentElement.style;
      if (accent) root.setProperty("--accent", accent);
      else root.removeProperty("--accent");

      // The new picture fades in over the old one, which then goes away.
      backdrops.append(backdrop);
      backdrop
        .animate([{ opacity: 0 }, { opacity: 1 }], fade)
        .finished.then(() => {
          while (backdrops.lastChild === backdrop && backdrop.previousSibling) {
            backdrop.previousSibling.remove();
          }
        })
        .catch(() => {});

      // So the next change doesn't have to wait for its picture.
      if (cycling) prepare(films[(index + 1) % films.length]);
    }

    header.before(
      element(
        "section",
        "",
        { id: "films" },
        backdrops,
        feature,
        ...(films.length > 1 ? [carousel] : []), // nothing to pick from with one film
      ),
    );
    select(0);
    turn();
  }

  let shown = null;
  try {
    shown = localStorage.getItem(CACHE);
    if (shown) show(JSON.parse(shown));
  } catch {
    shown = null;
  }

  homepageData("Films")
    .then(({ Items }) => {
      if (!Array.isArray(Items)) throw new Error("no film list in the answer");
      const latest = JSON.stringify(Items);
      if (latest === shown) return;
      show(Items);
      localStorage.setItem(CACHE, latest);
    })
    // Without a list the page still works, only without films at the top.
    .catch((error) => console.error("Film list failed:", error));

  // Matches the phone's status bar to the page.
  for (const meta of document.querySelectorAll('meta[name="theme-color"]')) meta.content = "#150d0a";
})();

// Unfinished films in the Jellyfin card, as rows like the torrents next to it.
(() => {
  const EVERY = 60000; // ms between updates

  const card = document.querySelector('.service[data-name="Jellyfin"] .service-card');
  const link = card?.querySelector("a");
  if (!link) return;
  const jellyfin = new URL(link.href).origin;
  const list = element("div", "unfinished");

  function row(film) {
    const { PlaybackPositionTicks: position = 0, PlayedPercentage: percent = 0 } = film.UserData ?? {};
    const progress = element("div", "progress");
    progress.style.width = `${Math.min(Math.max(percent, 0), 100)}%`;
    return element(
      "a",
      "",
      { href: `${jellyfin}/web/#/details?id=${film.Id}` },
      progress,
      element("span", "name", { textContent: film.Name, title: film.Name }),
      element("span", "left", {
        textContent: `${duration(film.RunTimeTicks - position) || "1 min"} left`,
      }),
    );
  }

  let shown = "";
  async function update() {
    if (document.hidden) return;
    try {
      const { Items } = await homepageData("Unfinished");
      if (!Array.isArray(Items)) throw new Error("no film list in the answer");
      const latest = JSON.stringify(Items);
      if (latest === shown) return;
      shown = latest;
      list.replaceChildren(...Items.map(row));
      // Without any, the card keeps Homepage's "No Active Streams".
      if (Items.length) card.append(list);
      else list.remove();
    } catch (error) {
      console.error("Unfinished films failed:", error);
    }
  }

  update();
  setInterval(update, EVERY);
  document.addEventListener("visibilitychange", update);
})();

// "More stats": a section under the main stats that opens on demand. Nothing is
// fetched while it is closed or the page is in the background.
(() => {
  const OPEN = "more-stats"; // remembers on each device whether it was open
  const EVERY = 3000; // ms between updates
  const SPAN = 300; // seconds in the network graphs. Glances measures every 5.

  const header = document.querySelector("#information-widgets");
  if (!header) return;

  const GIB = 1024 ** 3;
  const gib = (bytes) => `${(bytes / GIB).toFixed(1)} GiB`;
  const gb = (bytes) => `${(bytes / 1e9).toFixed(1)} GB`;
  function speed(bytes) {
    if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MiB/s`;
    return `${Math.round(bytes / 1024)} KiB/s`;
  }

  // One line with a label, a value and a bar, like the main stats.
  function meter(label) {
    const value = element("span", "value", { textContent: "–" });
    const fill = element("div", "fill");
    const node = element(
      "div",
      "meter",
      {},
      element("span", "label", { textContent: label, title: label }),
      value,
      element("div", "bar", {}, fill),
    );
    return {
      node,
      set(text, percent) {
        value.textContent = text;
        fill.style.width = `${Math.min(Math.max(percent, 0), 100)}%`;
      },
    };
  }

  // Replaces a list of meters: [label, value, percent].
  function fillList(list, rows) {
    list.replaceChildren(
      ...rows.map(([label, text, percent]) => {
        const row = meter(label);
        row.set(text, percent);
        return row.node;
      }),
    );
  }

  function graph(label) {
    const SVG = "http://www.w3.org/2000/svg";
    const value = element("span", "value", { textContent: "–" });
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", `0 0 ${SPAN} 100`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    const area = document.createElementNS(SVG, "path");
    svg.append(area);
    return {
      node: element(
        "div",
        "graph",
        {},
        element("span", "label", { textContent: label }),
        value,
        svg,
      ),
      // Points are [seconds ago, bytes per second], oldest first.
      set(points) {
        value.textContent = speed(points.at(-1)[1]);
        // At least 100 KiB/s high, so background noise stays flat.
        const top = Math.max(...points.map(([, bytes]) => bytes), 100 * 1024);
        const x = (ago) => (SPAN - ago).toFixed(1);
        const line = points.map(([ago, bytes]) => `L${x(ago)} ${(98 - (bytes / top) * 94).toFixed(1)}`);
        area.setAttribute("d", `M${x(points[0][0])} 100 ${line.join(" ")} L${SPAN} 100 Z`);
      },
    };
  }

  const swap = meter("Swap");
  const gpu = meter("GPU");
  const battery = meter("Battery");
  const programs = element("div", "list");
  const download = graph("Download");
  const upload = graph("Upload");
  const disk = element("div", "list");
  const films = element("div", "list");
  const problem = element("p", "problem", { hidden: true });

  const block = (name, title, ...children) =>
    element("section", "", {}, element("h3", name, { textContent: title }), ...children);
  const largestTitle = element("h3", "largest", { textContent: "Largest films" });
  const details = element(
    "details",
    "",
    { id: "more-stats" },
    element("summary", "", { textContent: "More stats" }),
    problem,
    element(
      "div",
      "blocks",
      {},
      block("server", "Server", swap.node, gpu.node, battery.node),
      block("programs", "Memory by program", programs),
      block("network", "Network, last 5 minutes", download.node, upload.node),
      block("disk", "Media disk", disk, largestTitle, films),
    ),
  );

  async function showSwap() {
    const { used, total, percent } = await homepageData("Swap");
    swap.set(`${gib(used)} of ${gib(total)}`, percent);
  }

  async function showGpu() {
    const [card] = await homepageData("GPU");
    gpu.node.hidden = card?.proc == null;
    if (card?.proc != null) gpu.set(`${Math.round(card.proc)}%`, card.proc);
  }

  async function showBattery() {
    const entry = (await homepageData("Sensors")).find(({ type }) => type === "battery");
    battery.node.hidden = !entry;
    if (!entry) return;
    const unplugged = entry.status === "Discharging";
    battery.set(`${entry.value}%${unplugged ? ", unplugged" : ""}`, entry.value);
  }

  async function showPrograms() {
    // Firefox runs its tabs under other names.
    const tabs = /^(Isolated |Web Content|WebExtensions|Privileged Cont|RDD Process|Socket Process|Utility Process)/;
    const sizes = new Map();
    for (const { name, memory_info } of await homepageData("Programs")) {
      const program = tabs.test(name) ? "firefox" : name;
      sizes.set(program, (sizes.get(program) ?? 0) + (memory_info?.rss ?? 0));
    }
    const top = [...sizes].sort((a, b) => b[1] - a[1]).slice(0, 5);
    fillList(
      programs,
      top.map(([name, size]) => [name, gib(size), (size / top[0][1]) * 100]),
    );
  }

  async function showNetwork() {
    // Only real network cards, see glances/glances.conf.
    const history = await homepageData("Network"); // { eth0_bytes_recv_...: [[time, speed], ...] }
    for (const [direction, where] of [["recv", download], ["sent", upload]]) {
      const cards = Object.entries(history)
        .filter(([key]) => key.endsWith(`_bytes_${direction}_rate_per_sec`))
        .map(([, points]) => points)
        .sort((a, b) => b.length - a.length);
      if (!cards[0]?.length) continue;
      const now = Date.parse(cards[0].at(-1)[0]);
      const points = cards[0]
        .map(([time], i) => [
          (now - Date.parse(time)) / 1000,
          // Counted from the end: a card that came up later has fewer points.
          cards.reduce((sum, card) => sum + (card.at(i - cards[0].length)?.[1] ?? 0), 0),
        ])
        .filter(([ago]) => ago <= SPAN);
      where.set(points);
    }
  }

  async function showDisk() {
    const [{ Items }, answer] = await Promise.all([
      homepageData("Sizes"),
      fetch("/api/widgets/resources?type=disk&target=/srv/media").then((response) => response.json()),
    ]);
    // Episodes count towards their series.
    const sizes = new Map();
    for (const item of Items) {
      const name = item.SeriesName ?? item.Name;
      const size = (item.MediaSources ?? []).reduce((sum, source) => sum + (source.Size ?? 0), 0);
      sizes.set(name, (sizes.get(name) ?? 0) + size);
    }
    const largest = [...sizes].sort((a, b) => b[1] - a[1]);
    const library = largest.reduce((sum, [, size]) => sum + size, 0);
    const { size: total, available } = answer.drive;
    const share = (bytes) => (bytes / total) * 100;
    fillList(disk, [
      ["Films and series", gb(library), share(library)],
      ["Everything else", gb(total - available - library), share(total - available - library)],
      ["Free", `${gb(available)} of ${gb(total)}`, share(available)],
    ]);
    largestTitle.hidden = !largest.length;
    fillList(
      films,
      largest.slice(0, 5).map(([name, size]) => [name, gb(size), (size / largest[0][1]) * 100]),
    );
  }

  async function update(...jobs) {
    const results = await Promise.allSettled(jobs.map((job) => job()));
    const failed = results.filter(({ status }) => status === "rejected");
    for (const { reason } of failed) console.error("More stats:", reason);
    return failed.length;
  }

  let timer = null;
  async function live() {
    timer = null;
    const failed = await update(showSwap, showGpu, showBattery, showPrograms, showNetwork);
    problem.hidden = !failed;
    problem.textContent =
      "Some server stats can't be read. On the server, run: ./media.sh start glances";
    if (details.open && !document.hidden) timer ??= setTimeout(live, EVERY);
  }

  function start() {
    if (!details.open || document.hidden) return;
    clearTimeout(timer);
    live();
  }

  details.addEventListener("toggle", () => {
    localStorage.setItem(OPEN, details.open ? "open" : "closed");
    if (!details.open) return clearTimeout(timer);
    start();
    update(showDisk);
  });
  document.addEventListener("visibilitychange", start);

  header.after(details);
  if (localStorage.getItem(OPEN) === "open") details.open = true; // fires toggle
})();

// Pull down from the top of the page to refresh, on touch screens.
// Does the same as the refresh button on desktop: /api/revalidate, then reload.
(() => {
  const TRIGGER = 64; // px the page has to move before letting go refreshes
  const MAX = 96; // px it can move at most

  const root = document.documentElement;
  const spinner = document.createElement("div");
  spinner.id = "pull-refresh";
  spinner.setAttribute("role", "status");
  spinner.innerHTML =
    '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" pathLength="100"/></svg>';
  document.body.append(spinner);

  let start = null; // where the finger went down, null when not tracking
  let pulling = false;
  let refreshing = false;
  let distance = 0;

  function move(px) {
    distance = px;
    root.style.setProperty("--pull", `${px}px`);
    root.style.setProperty("--pull-progress", Math.min(px / TRIGGER, 1));
  }

  function reset() {
    start = null;
    pulling = false;
    refreshing = false;
    root.classList.remove("pull-active", "pull-refreshing");
    spinner.removeAttribute("aria-label");
    move(0);
  }

  async function refresh() {
    refreshing = true;
    root.classList.remove("pull-active");
    root.classList.add("pull-refreshing");
    spinner.setAttribute("aria-label", "Refreshing");
    move(TRIGGER);
    try {
      const response = await fetch("/api/revalidate", { signal: AbortSignal.timeout(15000) });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      window.location.reload();
    } catch (error) {
      console.error("Pull to refresh failed:", error);
      reset();
    }
  }

  document.addEventListener(
    "touchstart",
    (event) => {
      if (refreshing) return;
      if (event.touches.length > 1) return reset();
      const scroller = event.target.closest("#inner_wrapper");
      if (!scroller || scroller.scrollTop > 0 || event.target.closest("[role=dialog]")) return;
      // Inside a scrolled list, pulling down scrolls that list back up first.
      if (event.target.closest(".service-card")?.scrollTop > 0) return;
      start = { x: event.touches[0].clientX, y: event.touches[0].clientY };
    },
    { passive: true },
  );

  // Not passive: preventDefault stops the browser's own bounce or refresh.
  document.addEventListener(
    "touchmove",
    (event) => {
      if (!start) return;
      const dx = event.touches[0].clientX - start.x;
      const dy = event.touches[0].clientY - start.y;
      if (!pulling) {
        if (dx === 0 && dy === 0) return;
        // Scrolling down, swiping sideways, or the browser already took over.
        if (dy <= Math.abs(dx) || !event.cancelable) {
          start = null;
          return;
        }
        pulling = true;
        root.classList.add("pull-active");
      }
      if (event.cancelable) event.preventDefault();
      // Moves at half finger speed, up to MAX.
      move(Math.min(Math.max(dy, 0) / 2, MAX));
    },
    { passive: false },
  );

  document.addEventListener("touchend", () => {
    if (refreshing || !start) return;
    if (pulling && distance >= TRIGGER) {
      start = null;
      pulling = false;
      refresh();
    } else {
      reset();
    }
  });

  document.addEventListener("touchcancel", () => {
    if (!refreshing) reset();
  });

  // Back can restore the page exactly as it was left, spinner included.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) reset();
  });
})();
