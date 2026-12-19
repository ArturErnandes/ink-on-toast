// Called by Playwright in print media. All content and assets are local.
async (assets) => {
  const box = el => el.getBoundingClientRect();
  const all = (root, selector) => Array.from(root.querySelectorAll(selector));
  const lines = el => Math.round(box(el).height / parseFloat(getComputedStyle(el).lineHeight));
  const probe = document.querySelector("main");
  await Promise.all([...document.fonts].map(face => face.load()));
  await document.fonts.ready;

  function fitLead(row) {
    // Keep an equal measure unless a different split saves at least one line.
    for (const pair of all(row, ".columns")) {
      if (pair.children.length !== 2) continue;
      let shortest = box(pair).height;
      let tracks = "";
      for (const left of [48, 52, 46, 54]) {
        pair.style.gridTemplateColumns = `minmax(0,${left}fr) minmax(0,${100-left}fr)`;
        const height = box(pair).height;
        if (height < shortest - 1) {
          shortest = height;
          tracks = pair.style.gridTemplateColumns;
        }
      }
      pair.style.gridTemplateColumns = tracks;
    }

    // Use the actual shortfall plus a rounding allowance. A larger overrun
    // still goes to pagination. Never scale the type, captions or QR codes.
    const excess = box(row).height - box(row.closest("main")).height + 2;
    if (excess <= 0) return;
    const art = all(row, ".lead > .body > .art img");
    const heights = art.map(img => box(img).height);
    const total = heights.reduce((a, b) => a + b, 0);
    if (!total) return;
    const scale = Math.max(.85, 1 - excess / total);
    art.forEach((img, i) => img.style.height = heights[i] * scale + "px");
  }

  async function prepare(root) {
    await Promise.all(all(root, "img[data-file]").map(img => {
      img.src = assets[img.dataset.file];
      return img.decode();
    }));
    // Size only display type. Body copy keeps the same point size in every candidate.
    for (const el of all(root, "[data-fit], .lead.plain > h1")) {
      const field = box(el).width;
      const base = parseFloat(getComputedStyle(el).fontSize);
      const range = document.createRange();
      range.selectNodeContents(el);
      el.style.whiteSpace = "nowrap";
      const width = range.getBoundingClientRect().width;
      el.style.whiteSpace = "";
      const scale = Math.min(1, field / Math.max(1, width) * 0.995);
      if (el.hasAttribute("data-fit") || scale > .86) {
        el.style.fontSize = base * scale + "px";
      } else {
        // Use the section and split-head sizes first. Keep very long titles
        // readable at the smallest step, even if they need another line.
        for (const pt of [43.2, 36.5, 32, 28]) {
          el.style.fontSize = pt + "pt";
          if (lines(el) <= 2) break;
        }
      }
    }
    for (const row of all(root, ".strip.fit")) fitLead(row);
    // Align peer headlines and data tables before measuring the row's final height.
    for (const grid of all(root, ".grid")) {
      if (grid.children.length < 2) continue;
      const heads = all(grid, ":scope > article > h1");
      const tallest = Math.max(...heads.map(h => box(h).height));
      heads.forEach(h => h.style.minHeight = tallest + "px");
      const tables = all(grid, ".data");
      if (tables.length !== grid.children.length) continue;
      const tops = tables.map(el => box(el).top);
      const offset = Math.max(...tops);
      if (offset - Math.min(...tops) > 48) continue;
      tables.forEach((el, i) => {
        el.style.marginTop = parseFloat(getComputedStyle(el).marginTop) + offset - tops[i] + "px";
      });
    }
  }

  function bounds(sheet, errors) {
    const main = sheet.querySelector("main");
    const content = box(main);
    const paper = box(sheet);
    const safe = {left: content.left, right: content.right,
                  top: paper.top + 24, bottom: paper.bottom - 24};
    const outside = (rect, area) =>
      rect.left < area.left - 1 || rect.top < area.top - 1 ||
      rect.right > area.right + 1 || rect.bottom > area.bottom + 1;

    for (const row of all(main, ".strip")) {
      if (outside(box(row), content)) errors.add("body exceeds print area");
    }
    const check = (el, rect) => {
      const story = el.closest("article");
      // Text ranges include the font's entire ascent, even for short display lines.
      // Check the article's horizontal bounds and the full printable body vertically.
      const area = story ? {left: box(story).left, right: box(story).right,
                            top: content.top, bottom: content.bottom} : safe;
      if (outside(rect, safe) || outside(rect, area)) {
        errors.add((story?.dataset.story || el.tagName) + ": outside column");
      }
    };
    for (const el of all(sheet, "img, svg, table, figure, .bars, .timeline")) {
      check(el, box(el));
    }
    const walker = document.createTreeWalker(sheet, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    for (let t = walker.nextNode(); t; t = walker.nextNode()) {
      if (!t.textContent.trim()) continue;
      range.selectNodeContents(t);
      for (const r of range.getClientRects()) {
        if (r.width && r.height) check(t.parentElement, r);
      }
    }
  }

  // Read the actual typeset elements. Never attach a second copy of the input
  // text to the markup: it would survive a dropped paragraph in the renderer.
  const fields = {
    headline: "h1", deck: ".deck", prose: "h3, .copy, .aside",
    image: ".art img", imageCaption: ".art figcaption",
    columns: "thead tr", cells: "tbody td", tableCaption: ".data figcaption",
    share: ".stat strong, .stat p, .matrix .key > span",
    chart: ".chart .meta span, .bars > span, .bars > b, .chart figcaption",
    timeline: ".timeline b, .timeline span", quote: "blockquote",
    list: "li", language: ".code .mono", code: "pre",
    diagram: ".diagram .node, .diagram .arrow, .diagram figcaption",
    formula: ".formula > div, .formula figcaption"
  };
  const sectionFields = {
    sectionTitle: ".section h2, .kicker h2, [data-section-title]",
    subtitle: ":scope > p.mono, .section > div > span",
    intro: ":scope > p:not(.mono), .section > p"
  };
  const visible = el => el.checkVisibility({visibilityProperty: true, opacityProperty: true});
  function readCopy(article) {
    const copy = {};
    if (!article.previousElementSibling) {
      const strip = article.closest(".strip");
      for (const [field, selector] of Object.entries(sectionFields)) {
        const el = strip.querySelector(selector);
        if (el && el.textContent && visible(el)) copy[field] = [el.textContent];
      }
    }
    for (const [field, selector] of Object.entries(fields)) {
      const nodes = all(article, selector).filter(visible);
      if (field === "chart" && article.classList.contains("split")) {
        // The last chart moved up beside the share. Restore source order for the check.
        const moved = el => Number(!!el.closest(".figures"));
        nodes.sort((a, b) => moved(a) - moved(b));
      }
      const values = nodes.map(el => {
        if (el.tagName === "IMG") return el.dataset.file;
        if (el.tagName === "TR") {
          return all(el, "th").filter(visible).map(th => th.textContent).join("\n");
        }
        // Read the original case under CSS text-transform: uppercase.
        return el.textContent;
      });
      if (values.length) copy[field] = values;
    }
    return copy;
  }

  window.press = {
    async measure(items) {
      probe.innerHTML = items.join("");
      await prepare(probe);
      const metrics = Array.from(probe.children, row => {
        const heights = all(row, "article").map(a => box(a).height);
        const title = row.querySelector(".lead h1");
        return {height: box(row).height,
                imbalance: Math.max(...heights) - Math.min(...heights),
                lines: title ? lines(title) : 0};
      });
      probe.replaceChildren();
      return metrics;
    },
    async finish(pages) {
      // Reproduce the same natural row heights used in the search. Flex growth
      // fills leftover space and would make every sheet look 100% occupied.
      document.body.className = "measuring";
      document.body.innerHTML = pages.join("");
      await prepare(document.body);
      const sheets = all(document, ".sheet");
      const fill = sheets.map(sheet => {
        const main = sheet.querySelector("main");
        const used = all(main, ".strip").reduce((sum, row) => sum + box(row).height, 0);
        return used / box(main).height;
      });
      document.body.className = "";
      return sheets.map((sheet, i) => {
        const paper = box(sheet);
        const errors = new Set();
        bounds(sheet, errors);
        const qr = all(sheet, ".source").map(link => {
          const r = box(link.querySelector("img"));
          return {key: link.dataset.source,
            x: (r.left - paper.left) / paper.width, y: (r.top - paper.top) / paper.height,
            w: r.width / paper.width, h: r.height / paper.height};
        });
        const articles = all(sheet, "article");
        return {text: sheet.innerText, errors: [...errors], qr, fill_ratio: fill[i],
          stories: articles.map(a => a.dataset.story), copy: articles.map(readCopy)};
      });
    }
  };
  return box(probe).height;
}
