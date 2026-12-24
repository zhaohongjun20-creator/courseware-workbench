(() => {
  "use strict";

  const state = {
    jobs: [],
    currentJob: null,
    stagedFiles: [],
    activeTab: "outline",
    practiceSubMode: "flashcards",
    fcIndex: 0,
    fcFlipped: false,
    fcMastered: new Set(),
    quizAnswers: {},
    quizSubmitted: false,
    quizWrongOnly: false,
    mindmapScale: 1,
    mindmapCollapsed: new Set(),
    settings: null,
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  let toastTimer = null;
  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      t.hidden = true;
    }, 2600);
  }

  async function api(url, opts = {}) {
    const resp = await fetch(url, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error || `请求失败 (HTTP ${resp.status})`);
    }
    return data;
  }

  // Color scheme management (follows Modern Web Guidance dark-mode-toggle)
  function getStoredScheme() {
    try {
      const v = localStorage.getItem("color-scheme");
      return v === "light" || v === "dark" ? v : "system";
    } catch (_) {
      return "system";
    }
  }

  function applyColorScheme(pref) {
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (pref === "light" || pref === "dark") {
      meta.content = pref;
      try {
        localStorage.setItem("color-scheme", pref);
      } catch (_) {}
    } else {
      meta.content = "light dark";
      try {
        localStorage.removeItem("color-scheme");
      } catch (_) {}
    }
  }

  window.addEventListener("storage", (ev) => {
    if (ev.key === "color-scheme") {
      applyColorScheme(getStoredScheme());
    }
  });

  // Dialog light-dismiss fallback for browsers without closedby support
  function bindDialogLightDismiss(dialog) {
    if (!dialog) return;
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      dialog.addEventListener("click", (event) => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        const inside =
          rect.top <= event.clientY &&
          event.clientY <= rect.top + rect.height &&
          rect.left <= event.clientX &&
          event.clientX <= rect.left + rect.width;
        if (!inside) dialog.close();
      });
    }
  }

  // Upload staging
  function addStagedFiles(fileList) {
    for (const file of Array.from(fileList || [])) {
      const exists = state.stagedFiles.some(
        (f) => f.name === file.name && f.size === file.size
      );
      if (!exists) state.stagedFiles.push(file);
    }
    renderStagedFiles();
  }

  function renderStagedFiles() {
    const wrap = $("staged-files");
    wrap.replaceChildren();
    wrap.hidden = state.stagedFiles.length === 0;
    $("btn-submit").disabled = state.stagedFiles.length === 0;

    state.stagedFiles.forEach((f, idx) => {
      const row = el("div", "staged-item");
      const kb = Math.max(1, Math.round(f.size / 1024));
      row.appendChild(el("span", "staged-name", `${f.name} (${kb} KB)`));
      const rm = el("button", "staged-remove", "移除");
      rm.type = "button";
      rm.addEventListener("click", () => {
        state.stagedFiles.splice(idx, 1);
        renderStagedFiles();
      });
      row.appendChild(rm);
      wrap.appendChild(row);
    });
  }

  async function submitUploads() {
    if (!state.stagedFiles.length) return;
    const status = $("upload-status");
    status.classList.remove("error");
    status.textContent = "正在拆页解析并生成学习包...";
    $("btn-submit").disabled = true;

    try {
      const fd = new FormData();
      state.stagedFiles.forEach((f) => fd.append("files", f, f.name));
      fd.append("title", $("input-title").value.trim());
      fd.append("custom_focus", $("input-focus").value.trim());
      const modeInput = document.querySelector('input[name="run-mode"]:checked');
      fd.append("mode", modeInput ? modeInput.value : "local");

      const job = await api("/api/jobs", { method: "POST", body: fd });
      state.stagedFiles = [];
      $("input-title").value = "";
      $("input-focus").value = "";
      renderStagedFiles();
      status.textContent = "生成完成。";
      await refreshJobs(job.meta.id);
      showToast("学习包已生成");
    } catch (err) {
      status.classList.add("error");
      status.textContent = err.message;
      $("btn-submit").disabled = state.stagedFiles.length === 0;
    }
  }

  async function refreshJobs(selectJobId = null) {
    const res = await api("/api/jobs");
    state.jobs = res.jobs || [];
    renderHistory();

    const targetId = selectJobId || (state.currentJob && state.currentJob.meta.id);
    if (targetId && state.jobs.some((j) => j.id === targetId)) {
      await loadJob(targetId);
    } else if (!state.currentJob && state.jobs.length > 0) {
      await loadJob(state.jobs[0].id);
    } else if (state.jobs.length === 0) {
      state.currentJob = null;
      renderWorkspace();
    }
  }

  function renderHistory() {
    const list = $("history-list");
    const q = $("history-search").value.trim().toLowerCase();
    const filtered = state.jobs.filter(
      (j) => !q || String(j.title || "").toLowerCase().includes(q)
    );
    $("history-count").textContent = `${state.jobs.length} 份`;
    list.replaceChildren();

    if (!filtered.length) {
      list.appendChild(el("li", "field-hint", state.jobs.length ? "无匹配结果" : "还没有历史课件"));
      return;
    }

    filtered.forEach((job) => {
      const li = el(
        "li",
        "history-item" + (state.currentJob && state.currentJob.meta.id === job.id ? " active" : "")
      );
      const main = el("div", "history-main");
      main.appendChild(el("div", "history-title", job.title || "未命名课件"));
      main.appendChild(
        el(
          "div",
          "history-sub",
          `${job.block_count} 页 · ${job.flashcard_count} 闪卡 · ${job.engine === "local" ? "本地预解析" : job.engine}`
        )
      );
      li.appendChild(main);

      const del = el("button", "btn-icon", "删除");
      del.type = "button";
      del.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        if (!confirm(`确定删除「${job.title}」吗？`)) return;
        await api(`/api/jobs/${encodeURIComponent(job.id)}`, { method: "DELETE" });
        if (state.currentJob && state.currentJob.meta.id === job.id) {
          state.currentJob = null;
        }
        await refreshJobs();
        showToast("已删除课件任务");
      });
      li.appendChild(del);

      li.addEventListener("click", () => loadJob(job.id));
      list.appendChild(li);
    });
  }

  async function loadJob(jobId) {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    state.currentJob = data;
    state.fcIndex = 0;
    state.fcFlipped = false;
    state.fcMastered = new Set();
    state.quizAnswers = {};
    state.quizSubmitted = false;
    state.quizWrongOnly = false;
    state.mindmapScale = 1;
    state.mindmapCollapsed = new Set();
    renderHistory();
    renderWorkspace();
  }

  function renderWorkspace() {
    const hasJob = Boolean(state.currentJob);
    $("empty-state").hidden = hasJob;
    $("job-view").hidden = !hasJob;
    $("btn-handoff").disabled = !hasJob;
    if (!hasJob) return;

    const { meta, parsed, study_pack: pack } = state.currentJob;
    $("job-title").textContent = pack.course_title || meta.title || "未命名课件";
    $("job-summary").textContent = pack.one_line_summary || "";
    $("job-meta").textContent = [
      `引擎：${pack.engine === "local" ? "零 API 本地结构化解析" : pack.engine}`,
      `难度：${pack.difficulty || "进阶"}`,
      `预计复习 ${pack.estimated_study_minutes || 20} 分钟`,
      `${parsed.stats.file_count} 份源文件 / ${parsed.stats.block_count} 页 / ${parsed.stats.total_chars} 字`,
    ].join(" · ");

    const alertEl = $("job-alert");
    if (meta.llm_error) {
      alertEl.textContent = `模型调用未成功，已自动回退为本地解析版：${meta.llm_error}`;
      alertEl.hidden = false;
    } else if (parsed.warnings && parsed.warnings.length) {
      alertEl.textContent = parsed.warnings.join(" ");
      alertEl.hidden = false;
    } else {
      alertEl.hidden = true;
    }

    renderOutline(pack);
    renderPlainGuide(pack);
    renderPractice(pack);
    renderMindmap(pack);
    renderSources(parsed, meta.id);
    switchTab(state.activeTab);
  }

  function switchTab(name) {
    state.activeTab = name;
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.setAttribute("aria-selected", String(btn.dataset.tab === name));
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `panel-${name}`);
    });
  }

  function renderOutline(pack) {
    const panel = $("panel-outline");
    panel.replaceChildren();
    const sections = pack.outline || [];
    if (!sections.length) {
      panel.appendChild(el("p", "field-hint", "暂无大纲内容。"));
      return;
    }
    sections.forEach((sec, idx) => {
      const art = el("article", "content-section");
      art.appendChild(el("h2", "", `${idx + 1}. ${sec.section_title || "未命名章节"}`));
      if (sec.source_refs && sec.source_refs.length) {
        art.appendChild(el("p", "section-meta", `对应原课件：${sec.source_refs.join("、")}`));
      }
      if (sec.summary) {
        art.appendChild(el("p", "prose", sec.summary));
      }
      const ul = el("ul", "kp-list");
      (sec.key_points || []).forEach((kp) => {
        const li = el("li");
        const prefix = kp.importance === "high" ? "【核心考点】" : "【要点】";
        li.appendChild(el("span", kp.importance === "high" ? "kp-strong" : "", prefix + (kp.point || "")));
        if (kp.pitfall) {
          li.appendChild(el("span", "pitfall-note", `易错提醒：${kp.pitfall}`));
        }
        ul.appendChild(li);
      });
      art.appendChild(ul);
      panel.appendChild(art);
    });
  }

  function renderPlainGuide(pack) {
    const panel = $("panel-guide");
    panel.replaceChildren();
    const items = pack.plain_guide || [];
    if (!items.length) {
      panel.appendChild(el("p", "field-hint", "暂无大白话精讲内容。"));
      return;
    }
    items.forEach((item, idx) => {
      const art = el("article", "content-section");
      art.appendChild(el("h2", "", `${idx + 1}. ${item.topic || "核心主题"}`));
      if (item.source_refs && item.source_refs.length) {
        art.appendChild(el("p", "section-meta", `出处：${item.source_refs.join("、")}`));
      }
      if (item.intuition) {
        art.appendChild(el("p", "prose", item.intuition));
      }
      if (item.steps && item.steps.length) {
        const ol = el("ol", "kp-list");
        item.steps.forEach((s) => ol.appendChild(el("li", "", s)));
        art.appendChild(ol);
      }
      if (item.takeaway) {
        art.appendChild(el("div", "takeaway-bar", `记住这一句：${item.takeaway}`));
      }
      panel.appendChild(art);
    });
  }

  function renderPractice(pack) {
    const panel = $("panel-practice");
    panel.replaceChildren();

    const header = el("div", "practice-switch");
    const seg = el("div", "segmented");
    seg.setAttribute("role", "radiogroup");
    [
      ["flashcards", `复习闪卡 (${(pack.flashcards || []).length})`],
      ["quiz", `交互自测 (${(pack.quiz || []).length})`],
    ].forEach(([val, label]) => {
      const lab = el("label", "seg-opt");
      const inp = document.createElement("input");
      inp.type = "radio";
      inp.name = "practice-mode";
      inp.value = val;
      inp.checked = state.practiceSubMode === val;
      inp.addEventListener("change", () => {
        state.practiceSubMode = val;
        renderPractice(pack);
      });
      lab.append(inp, el("span", "", label));
      seg.appendChild(lab);
    });
    header.appendChild(seg);
    panel.appendChild(header);

    if (state.practiceSubMode === "flashcards") {
      renderFlashcards(panel, pack.flashcards || []);
    } else {
      renderQuiz(panel, pack.quiz || []);
    }
  }

  function renderFlashcards(container, cards) {
    if (!cards.length) {
      container.appendChild(el("p", "field-hint", "当前学习包没有闪卡。"));
      return;
    }
    const cur = cards[state.fcIndex] || cards[0];
    const stage = el("div", "flashcard-stage");

    const pct = Math.round((state.fcMastered.size / cards.length) * 100);
    stage.appendChild(
      el("p", "section-meta", `已掌握 ${state.fcMastered.size} / ${cards.length} 张 (${pct}%) · 点击卡片或按空格键翻面`)
    );
    const bar = el("div", "fc-progress");
    const fill = el("div", "fc-progress-fill");
    fill.style.width = `${pct}%`;
    bar.appendChild(fill);
    stage.appendChild(bar);

    const card = el("div", "fc-card" + (state.fcFlipped ? " flipped" : ""));
    const masteredText = state.fcMastered.has(cur.id) ? " · 已掌握" : "";
    card.appendChild(
      el("div", "section-meta", `${state.fcFlipped ? "背面：参考答案" : "正面：点击翻面"} (${state.fcIndex + 1}/${cards.length})${masteredText}`)
    );
    card.appendChild(el("div", "fc-body", state.fcFlipped ? cur.back : cur.front));
    card.appendChild(
      el("div", "section-meta", [cur.tag, cur.source_ref].filter(Boolean).join(" · "))
    );
    card.addEventListener("click", () => {
      state.fcFlipped = !state.fcFlipped;
      renderPractice(state.currentJob.study_pack);
    });
    stage.appendChild(card);

    const actions = el("div", "fc-actions");
    const prev = el("button", "btn-subtle", "上一张");
    prev.type = "button";
    prev.addEventListener("click", () => {
      state.fcIndex = (state.fcIndex - 1 + cards.length) % cards.length;
      state.fcFlipped = false;
      renderPractice(state.currentJob.study_pack);
    });

    const flip = el("button", "btn-primary", state.fcFlipped ? "翻回正面" : "翻看答案");
    flip.type = "button";
    flip.addEventListener("click", () => {
      state.fcFlipped = !state.fcFlipped;
      renderPractice(state.currentJob.study_pack);
    });

    const mark = el("button", "btn-subtle", state.fcMastered.has(cur.id) ? "取消已掌握" : "标记已掌握");
    mark.type = "button";
    mark.addEventListener("click", () => {
      if (state.fcMastered.has(cur.id)) state.fcMastered.delete(cur.id);
      else state.fcMastered.add(cur.id);
      renderPractice(state.currentJob.study_pack);
    });

    const next = el("button", "btn-subtle", "下一张");
    next.type = "button";
    next.addEventListener("click", () => {
      state.fcIndex = (state.fcIndex + 1) % cards.length;
      state.fcFlipped = false;
      renderPractice(state.currentJob.study_pack);
    });

    actions.append(prev, flip, mark, next);
    stage.appendChild(actions);
    container.appendChild(stage);
  }

  function renderQuiz(container, questions) {
    if (!questions.length) {
      container.appendChild(el("p", "field-hint", "当前学习包没有自测题。"));
      return;
    }

    const visibleQuestions = state.quizWrongOnly
      ? questions.filter((q) => q.type === "mcq" && state.quizAnswers[q.id] !== q.answer_index)
      : questions;

    const list = el("div", "quiz-list");
    if (!visibleQuestions.length) {
      list.appendChild(el("p", "prose", "太棒了，所有选择题全部答对！"));
    }

    visibleQuestions.forEach((q, idx) => {
      const item = el("article", "quiz-item");
      item.appendChild(el("h3", "", `${idx + 1}. ${q.question}`));
      if (q.source_ref) {
        item.appendChild(el("p", "section-meta", `出处：${q.source_ref}`));
      }

      if (q.type === "mcq") {
        const opts = el("div", "opt-list");
        (q.options || []).forEach((opt, oi) => {
          let cls = "opt-btn";
          if (state.quizAnswers[q.id] === oi) cls += " selected";
          if (state.quizSubmitted) {
            if (oi === q.answer_index) cls += " correct";
            else if (state.quizAnswers[q.id] === oi) cls += " wrong";
          }
          const btn = el("button", cls, `${String.fromCharCode(65 + oi)}. ${opt}`);
          btn.type = "button";
          btn.addEventListener("click", () => {
            if (state.quizSubmitted) return;
            state.quizAnswers[q.id] = oi;
            renderPractice(state.currentJob.study_pack);
          });
          opts.appendChild(btn);
        });
        item.appendChild(opts);
      } else {
        const btn = el("button", "btn-subtle", state.quizAnswers[q.id] ? "收起参考答案" : "展开参考答案与踩分点");
        btn.type = "button";
        btn.addEventListener("click", () => {
          state.quizAnswers[q.id] = !state.quizAnswers[q.id];
          renderPractice(state.currentJob.study_pack);
        });
        item.appendChild(btn);
      }

      if ((q.type === "mcq" && state.quizSubmitted) || (q.type === "short" && state.quizAnswers[q.id])) {
        const text = `参考答案：${q.answer_text || ""}${q.explanation ? "\n解析：" + q.explanation : ""}`;
        item.appendChild(el("div", "explain-box", text));
      }

      list.appendChild(item);
    });

    const mcqs = questions.filter((q) => q.type === "mcq");
    if (mcqs.length) {
      const bar = el("div", "fc-actions");
      const submitBtn = el("button", "btn-primary", state.quizSubmitted ? "重置并重做" : "提交选择题判分");
      submitBtn.type = "button";
      submitBtn.addEventListener("click", () => {
        if (state.quizSubmitted) {
          state.quizAnswers = {};
          state.quizSubmitted = false;
          state.quizWrongOnly = false;
        } else {
          state.quizSubmitted = true;
        }
        renderPractice(state.currentJob.study_pack);
      });
      bar.appendChild(submitBtn);

      if (state.quizSubmitted) {
        const correctCount = mcqs.filter((q) => state.quizAnswers[q.id] === q.answer_index).length;
        bar.appendChild(el("span", "section-meta", `得分：${correctCount} / ${mcqs.length}`));
        if (correctCount < mcqs.length) {
          const wrongBtn = el("button", "btn-subtle", state.quizWrongOnly ? "显示全部题目" : "只看错题");
          wrongBtn.type = "button";
          wrongBtn.addEventListener("click", () => {
            state.quizWrongOnly = !state.quizWrongOnly;
            renderPractice(state.currentJob.study_pack);
          });
          bar.appendChild(wrongBtn);
        }
      }
      list.appendChild(bar);
    }

    container.appendChild(list);
  }

  function renderMindmap(pack) {
    const panel = $("panel-mindmap");
    panel.replaceChildren();

    const toolbar = el("div", "mindmap-toolbar");
    const leftCtrls = el("div", "mindmap-controls");
    const zoomOut = el("button", "btn-subtle", "缩小");
    const zoomReset = el("button", "btn-subtle", `${Math.round(state.mindmapScale * 100)}%`);
    const zoomIn = el("button", "btn-subtle", "放大");
    const expandAll = el("button", "btn-subtle", "全部展开");
    [zoomOut, zoomReset, zoomIn, expandAll].forEach((b) => (b.type = "button"));
    zoomOut.addEventListener("click", () => {
      state.mindmapScale = Math.max(0.6, +(state.mindmapScale - 0.15).toFixed(2));
      renderMindmap(pack);
    });
    zoomReset.addEventListener("click", () => {
      state.mindmapScale = 1;
      renderMindmap(pack);
    });
    zoomIn.addEventListener("click", () => {
      state.mindmapScale = Math.min(1.6, +(state.mindmapScale + 0.15).toFixed(2));
      renderMindmap(pack);
    });
    expandAll.addEventListener("click", () => {
      state.mindmapCollapsed.clear();
      renderMindmap(pack);
    });
    leftCtrls.append(zoomOut, zoomReset, zoomIn, expandAll);

    const rightCtrls = el("div", "mindmap-controls");
    const btnMd = el("button", "btn-subtle", "下载 Markdown");
    const btnHtml = el("button", "btn-primary", "下载独立交互复习 HTML");
    const btnJson = el("button", "btn-subtle", "下载 JSON");
    [btnMd, btnHtml, btnJson].forEach((b) => (b.type = "button"));
    btnMd.addEventListener("click", () => triggerExport("md"));
    btnHtml.addEventListener("click", () => triggerExport("html"));
    btnJson.addEventListener("click", () => triggerExport("json"));
    rightCtrls.append(btnMd, btnHtml, btnJson);

    toolbar.append(leftCtrls, rightCtrls);
    panel.appendChild(toolbar);
    panel.appendChild(el("p", "section-meta", "点击任意分支节点可折叠或展开子节点。"));

    const canvas = el("div", "mindmap-canvas");
    const ns = "http://www.w3.org/2000/svg";
    const nodes = [];
    const edges = [];
    const rowH = 42;
    const colW = 250;
    const boxW = 205;
    let leafY = 24;

    function layout(node, depth, pathKey) {
      const rawKids = Array.isArray(node.children) ? node.children : [];
      const isCollapsed = state.mindmapCollapsed.has(pathKey);
      const kids = isCollapsed ? [] : rawKids;

      if (!kids.length) {
        const y = leafY;
        leafY += rowH;
        const item = {
          label: String(node.label || ""),
          x: 20 + depth * colW,
          y,
          depth,
          pathKey,
          hasHiddenKids: rawKids.length > 0 && isCollapsed,
          hasKids: rawKids.length > 0,
        };
        nodes.push(item);
        return item;
      }

      const childItems = kids.map((c, idx) => layout(c, depth + 1, `${pathKey}.${idx}`));
      const y = (childItems[0].y + childItems[childItems.length - 1].y) / 2;
      const item = {
        label: String(node.label || ""),
        x: 20 + depth * colW,
        y,
        depth,
        pathKey,
        hasHiddenKids: false,
        hasKids: true,
      };
      nodes.push(item);
      childItems.forEach((ci) => edges.push([item, ci]));
      return item;
    }

    layout(pack.mindmap || { label: pack.course_title || "主题", children: [] }, 0, "r");

    const maxDepth = Math.max(...nodes.map((n) => n.depth), 1);
    const baseW = (maxDepth + 1) * colW + 40;
    const baseH = Math.max(280, leafY + 24);
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("width", String(Math.round(baseW * state.mindmapScale)));
    svg.setAttribute("height", String(Math.round(baseH * state.mindmapScale)));
    svg.setAttribute("viewBox", `0 0 ${baseW} ${baseH}`);

    edges.forEach(([a, b]) => {
      const p = document.createElementNS(ns, "path");
      const x1 = a.x + boxW;
      const y1 = a.y + 15;
      const x2 = b.x;
      const y2 = b.y + 15;
      const mx = (x1 + x2) / 2;
      p.setAttribute("d", `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`);
      p.setAttribute("fill", "none");
      p.setAttribute("stroke", "currentColor");
      p.setAttribute("stroke-opacity", "0.28");
      p.setAttribute("stroke-width", "1.6");
      svg.appendChild(p);
    });

    nodes.forEach((n) => {
      const g = document.createElementNS(ns, "g");
      if (n.hasKids && n.depth > 0) {
        g.setAttribute("class", "mindmap-node");
        g.addEventListener("click", () => {
          if (state.mindmapCollapsed.has(n.pathKey)) state.mindmapCollapsed.delete(n.pathKey);
          else state.mindmapCollapsed.add(n.pathKey);
          renderMindmap(pack);
        });
      }

      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", String(n.x));
      rect.setAttribute("y", String(n.y));
      rect.setAttribute("width", String(boxW));
      rect.setAttribute("height", "30");
      rect.setAttribute("rx", "7");
      rect.setAttribute("fill", n.depth === 0 ? "var(--accent)" : n.depth === 1 ? "var(--accent-soft)" : "var(--surface-alt)");
      rect.setAttribute("stroke", n.depth <= 1 ? "var(--accent)" : "var(--border)");
      g.appendChild(rect);

      const titleTag = document.createElementNS(ns, "title");
      titleTag.textContent = n.label;
      g.appendChild(titleTag);

      const txt = document.createElementNS(ns, "text");
      txt.setAttribute("x", String(n.x + 10));
      txt.setAttribute("y", String(n.y + 20));
      txt.setAttribute("font-size", "12.5");
      txt.setAttribute("font-weight", n.depth <= 1 ? "600" : "400");
      txt.setAttribute("fill", n.depth === 0 ? "#ffffff" : "var(--text)");
      const suffix = n.hasHiddenKids ? " (+)" : "";
      const clipped = n.label.length > 15 ? n.label.slice(0, 14) + "…" : n.label;
      txt.textContent = clipped + suffix;
      g.appendChild(txt);

      svg.appendChild(g);
    });

    canvas.appendChild(svg);
    panel.appendChild(canvas);
  }

  function renderSources(parsed, jobId) {
    const panel = $("panel-sources");
    panel.replaceChildren();
    const blocks = parsed.blocks || [];
    if (!blocks.length) {
      panel.appendChild(el("p", "field-hint", "未解析到文本或图片页。"));
      return;
    }

    const grid = el("div", "source-grid");
    blocks.forEach((b) => {
      const hasThumb = Boolean(b.thumbnail_rel);
      const row = el("article", "source-row" + (hasThumb ? "" : " no-thumb"));
      const left = el("div");
      left.appendChild(el("h3", "", `${b.label} · ${b.title}`));
      left.appendChild(
        el("p", "section-meta", `源文件：${b.source_file} · 提取 ${b.char_count} 字${b.needs_vision ? " · 建议视觉识图" : ""}`)
      );
      const bodyText = b.text + (b.notes ? `\n\n[讲师备注]\n${b.notes}` : "");
      left.appendChild(el("div", "source-text", bodyText || "（本页无提取文字）"));
      row.appendChild(left);

      if (hasThumb) {
        const img = document.createElement("img");
        img.className = "source-thumb";
        img.loading = "lazy";
        img.alt = `${b.label} 缩略图`;
        const fileName = b.thumbnail_rel.split("/").pop();
        img.src = `/jobs/${encodeURIComponent(jobId)}/thumbs/${encodeURIComponent(fileName)}`;
        row.appendChild(img);
      }

      grid.appendChild(row);
    });
    panel.appendChild(grid);
  }

  function triggerExport(format) {
    if (!state.currentJob) return;
    const id = encodeURIComponent(state.currentJob.meta.id);
    window.location.href = `/api/jobs/${id}/export?format=${encodeURIComponent(format)}`;
  }

  async function openSettingsModal() {
    const cfg = await api("/api/settings");
    state.settings = cfg;
    $("cfg-base-url").value = cfg.base_url || "";
    $("cfg-model").value = cfg.model || "";
    $("cfg-api-key").value = "";
    $("cfg-key-hint").textContent = cfg.has_api_key
      ? `当前已保存密钥：${cfg.api_key_masked}`
      : "当前未配置密钥（本地解析与 Antigravity 联动模式不受影响）";
    $("cfg-vision").checked = Boolean(cfg.enable_vision);
    $("cfg-autorun").checked = Boolean(cfg.auto_run_llm);
    $("settings-status").textContent = "";

    const pref = getStoredScheme();
    document.querySelectorAll('input[name="color-scheme-pref"]').forEach((inp) => {
      inp.checked = inp.value === pref;
    });

    $("settings-dialog").showModal();
  }

  function openHandoffModal() {
    if (!state.currentJob) return;
    $("handoff-prompt-box").value = state.currentJob.handoff_prompt || "";
    $("import-json-box").value = "";
    $("import-status").textContent = "";
    $("handoff-dialog").showModal();
  }

  async function bindEvents() {
    const dz = $("dropzone");
    const fi = $("file-input");

    dz.addEventListener("click", () => fi.click());
    dz.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        fi.click();
      }
    });
    fi.addEventListener("change", () => {
      addStagedFiles(fi.files);
      fi.value = "";
    });

    ["dragenter", "dragover"].forEach((evt) => {
      dz.addEventListener(evt, (e) => {
        e.preventDefault();
        dz.classList.add("dragover");
      });
    });
    ["dragleave", "drop"].forEach((evt) => {
      dz.addEventListener(evt, (e) => {
        e.preventDefault();
        dz.classList.remove("dragover");
      });
    });
    dz.addEventListener("drop", (e) => {
      addStagedFiles(e.dataTransfer.files);
    });

    $("btn-submit").addEventListener("click", submitUploads);
    $("history-search").addEventListener("input", renderHistory);

    const runDemo = async () => {
      showToast("正在生成真实示例 PPTX 并解析...");
      const job = await api("/api/demo", { method: "POST" });
      await refreshJobs(job.meta.id);
      showToast("示例课件学习包已就绪");
    };
    $("btn-demo").addEventListener("click", runDemo);
    $("btn-empty-demo").addEventListener("click", runDemo);

    $("btn-settings").addEventListener("click", openSettingsModal);
    $("btn-handoff").addEventListener("click", openHandoffModal);
    $("btn-export-md").addEventListener("click", () => triggerExport("md"));
    $("btn-export-html").addEventListener("click", () => triggerExport("html"));

    $("btn-reload-job").addEventListener("click", async () => {
      if (!state.currentJob) return;
      await loadJob(state.currentJob.meta.id);
      showToast("已重新读取磁盘最新学习包");
    });

    $("btn-regen-llm").addEventListener("click", async () => {
      if (!state.currentJob) return;
      const btn = $("btn-regen-llm");
      btn.disabled = true;
      btn.textContent = "正在调用模型精讲...";
      try {
        const updated = await api(`/api/jobs/${encodeURIComponent(state.currentJob.meta.id)}/generate`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode: "llm" }),
        });
        state.currentJob = updated;
        await refreshJobs(updated.meta.id);
        showToast("模型深度精讲已完成");
      } catch (err) {
        showToast(err.message);
        openSettingsModal();
      } finally {
        btn.disabled = false;
        btn.textContent = "用模型深度精讲";
      }
    });

    document.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Keyboard shortcuts for flashcards
    document.addEventListener("keydown", (e) => {
      if (state.activeTab !== "practice" || state.practiceSubMode !== "flashcards" || !state.currentJob) return;
      if (["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
      const cards = state.currentJob.study_pack.flashcards || [];
      if (!cards.length) return;
      if (e.code === "Space") {
        e.preventDefault();
        state.fcFlipped = !state.fcFlipped;
        renderPractice(state.currentJob.study_pack);
      } else if (e.key === "ArrowRight") {
        state.fcIndex = (state.fcIndex + 1) % cards.length;
        state.fcFlipped = false;
        renderPractice(state.currentJob.study_pack);
      } else if (e.key === "ArrowLeft") {
        state.fcIndex = (state.fcIndex - 1 + cards.length) % cards.length;
        state.fcFlipped = false;
        renderPractice(state.currentJob.study_pack);
      }
    });

    // Dialog close buttons & fallbacks
    document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const d = $(btn.dataset.closeDialog);
        if (d) d.close();
      });
    });
    bindDialogLightDismiss($("settings-dialog"));
    bindDialogLightDismiss($("handoff-dialog"));

    // Theme live preview
    document.querySelectorAll('input[name="color-scheme-pref"]').forEach((inp) => {
      inp.addEventListener("change", () => applyColorScheme(inp.value));
    });

    $("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const status = $("settings-status");
      status.classList.remove("error");
      try {
        await api("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            base_url: $("cfg-base-url").value.trim(),
            model: $("cfg-model").value.trim(),
            api_key: $("cfg-api-key").value.trim(),
            enable_vision: $("cfg-vision").checked,
            auto_run_llm: $("cfg-autorun").checked,
          }),
        });
        $("settings-dialog").close();
        showToast("设置已保存");
      } catch (err) {
        status.classList.add("error");
        status.textContent = err.message;
      }
    });

    $("btn-clear-key").addEventListener("click", async () => {
      await api("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clear_api_key: true }),
      });
      $("cfg-api-key").value = "";
      $("cfg-key-hint").textContent = "已清除本地密钥。";
      showToast("已清除密钥");
    });

    $("btn-copy-prompt").addEventListener("click", async () => {
      const text = $("handoff-prompt-box").value;
      try {
        await navigator.clipboard.writeText(text);
        showToast("已复制投喂指令，直接发给 Antigravity 即可");
      } catch (_) {
        $("handoff-prompt-box").select();
        document.execCommand("copy");
        showToast("已复制投喂指令");
      }
    });

    $("btn-import-json").addEventListener("click", async () => {
      const status = $("import-status");
      status.classList.remove("error");
      try {
        const parsed = JSON.parse($("import-json-box").value);
        const updated = await api(`/api/jobs/${encodeURIComponent(state.currentJob.meta.id)}/import`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ study_pack: parsed }),
        });
        state.currentJob = updated;
        $("handoff-dialog").close();
        await refreshJobs(updated.meta.id);
        showToast("已导入学习包 JSON");
      } catch (err) {
        status.classList.add("error");
        status.textContent = `导入失败：${err.message}`;
      }
    });
  }

  bindEvents().then(() => refreshJobs());
})();
