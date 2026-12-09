/* NailVesta 促销巡检（书签按钮）
   在 TikTok Shop 后台的 Flash Sale 活动页上点一下：
     1. 自动展开每个商品、滚到底，把所有 SKU 读出来（只读屏幕上的内容，不改任何东西、不多发请求）
     2. 按规则核对，出问题的行在页面上标红，右边弹一个清单
   该不该 5 折，只看产品图册（中台工作台「促销巡检」页上传图册 → 复制名单 → 第一次点书签时粘贴）：
     · 上架状态 = 待下架，并且「【新】加入 Secret Collection 时间」已经到了（≤ 现在）→ 必须 50% off
     · 待下架但时间还没到 → 还不该 5 折
   其它规则：
     · Action 开关必须是开的
     · 不该 5 折的款 → 必须等于这个链接的正常折扣（这个链接里不该 5 折的款里最多的那个折扣）
     · 同一款的 S / M / L 折扣必须一样
     · 图册里找不到的款（名字对不上）→ 黄色，请人确认
   名单里存的是「每款的状态 + 时间」，是不是已经该 5 折，每次点书签时按当时的时间现算。
   注意：只用 块注释，不用 双斜杠注释（书签会把整段代码压成一行）。 */
(function () {
  "use strict";
  var VER = "1208b";
  var KEY = "nv_promo_catalog";
  var PANEL_ID = "nv-promo-panel";
  var STYLE_ID = "nv-promo-style";
  var sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  var txt = function (el) { return el ? (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim() : ""; };

  if (window.__nvPromoRunning) { alert("巡检正在进行中，请稍等。"); return; }
  /* 这一行之后 main() 自己也会挡重复运行 */

  /* ───── 基础 ───── */
  function styleOf(name) {
    var m = String(name).match(/^(.*?)-(XXS|XS|S|M|L|XL|XXL)(-[^-]*)?$/i);
    return (m ? m[1] : String(name)).trim();
  }
  function sizeOf(name) {
    var m = String(name).match(/-(XXS|XS|S|M|L|XL|XXL)(-[^-]*)?$/i);
    return m ? m[1].toUpperCase() : "";
  }
  function norm(s) { return String(s).toLowerCase().replace(/[^a-z0-9]+/g, " ").trim(); }
  function loadCat() { try { return JSON.parse(localStorage.getItem(KEY) || "null"); } catch (e) { return null; } }
  function parseCat(text) {
    var t = String(text || "").trim().replace(/^NVPROMO:/, "");
    var o = JSON.parse(t);
    if (!o || !o.items || !o.items.length) throw new Error("名单是空的");
    return o;
  }
  function saveCat(o) { try { localStorage.setItem(KEY, JSON.stringify(o)); return true; } catch (e) { return false; } }
  function fmtDate(ts) { var d = new Date(ts); return (d.getMonth() + 1) + "/" + d.getDate() + (d.getHours() || d.getMinutes() ? " " + ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2) : ""); }
  function activityName() {
    var inp = document.querySelector('input[data-prefill-id="promotion_name"], #name_input');
    if (inp && inp.value) return inp.value.trim();
    var ph = document.querySelector(".theme-m4b-page-header-title [elementtiming], .theme-m4b-page-header-title");
    if (ph && txt(ph)) return txt(ph).replace(/\s*(Ongoing|Upcoming|Ended|Expired|Not started|进行中|未开始|已结束)\s*$/i, "");
    var cands = Array.prototype.slice.call(document.querySelectorAll("h1,h2"));
    for (var i = 0; i < cands.length; i++) {
      var t = txt(cands[i]);
      if (/flash|sale|promotion|deal/i.test(t) && t.length < 80) return t.replace(/\s*(Ongoing|Upcoming|Ended|Expired|进行中|未开始|已结束)\s*$/i, "");
    }
    return (document.title || "").split("|")[0].trim();
  }
  function fmtTime(ts) { var d = new Date(ts); return (d.getMonth() + 1) + "/" + d.getDate() + " " + ("0" + d.getHours()).slice(-2) + ":" + ("0" + d.getMinutes()).slice(-2); }
  function esc(s) { return String(s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }

  /* ───── 面板 ───── */
  function css() {
    if (document.getElementById(STYLE_ID)) return;
    var s = document.createElement("style");
    s.id = STYLE_ID;
    s.textContent =
      "#" + PANEL_ID + "{position:fixed;top:72px;right:16px;width:380px;max-height:calc(100vh - 96px);overflow:auto;z-index:2147483000;" +
      "background:#fff;border:1px solid #E7D2D9;border-radius:14px;box-shadow:0 12px 40px rgba(69,32,47,.22);font:13px/1.5 -apple-system,'PingFang SC','Microsoft YaHei',sans-serif;color:#2B2024}" +
      "#" + PANEL_ID + " .hd{position:sticky;top:0;background:#45202F;color:#F9EAEF;padding:10px 14px;display:flex;align-items:center;gap:8px;border-radius:14px 14px 0 0}" +
      "#" + PANEL_ID + " .hd b{flex:1;font-size:14px}" +
      "#" + PANEL_ID + " .hd button{background:none;border:0;color:#F9EAEF;font-size:18px;cursor:pointer;line-height:1}" +
      "#" + PANEL_ID + " .bd{padding:12px 14px}" +
      "#" + PANEL_ID + " .big{font-size:17px;font-weight:700;margin:2px 0 6px}" +
      "#" + PANEL_ID + " .ok{color:#1F7A4D}#" + PANEL_ID + " .bad{color:#B42318}#" + PANEL_ID + " .warn{color:#9A5600}" +
      "#" + PANEL_ID + " .muted{color:#7B6A70;font-size:12px}" +
      "#" + PANEL_ID + " .box{border-radius:10px;padding:8px 10px;margin:8px 0}" +
      "#" + PANEL_ID + " .box.bad{background:#FDECEA}#" + PANEL_ID + " .box.warn{background:#FFF1DB}#" + PANEL_ID + " .box.ok{background:#E7F4EC}" +
      "#" + PANEL_ID + " .grp{font-weight:700;margin:12px 0 4px}" +
      "#" + PANEL_ID + " .it{display:flex;gap:8px;align-items:flex-start;padding:6px 8px;border-radius:8px;cursor:pointer}" +
      "#" + PANEL_ID + " .it:hover{background:#FBE9EE}" +
      "#" + PANEL_ID + " .it i{font-style:normal;flex:none;width:8px;height:8px;border-radius:4px;margin-top:6px}" +
      "#" + PANEL_ID + " .it i.r{background:#D9534F}#" + PANEL_ID + " .it i.y{background:#E9A23B}" +
      "#" + PANEL_ID + " .btns{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}" +
      "#" + PANEL_ID + " .btns button{border:1px solid #E7D2D9;background:#fff;border-radius:8px;padding:5px 10px;cursor:pointer;font-size:12.5px;color:#2B2024}" +
      "#" + PANEL_ID + " .btns button.pri{background:#B4305F;border-color:#B4305F;color:#fff}" +
      "#" + PANEL_ID + " .bar{height:6px;border-radius:3px;background:#F3E5E9;overflow:hidden;margin:8px 0}" +
      "#" + PANEL_ID + " .bar i{display:block;height:100%;background:#B4305F;transition:width .3s}";
    document.head.appendChild(s);
  }
  function panel(html) {
    css();
    var p = document.getElementById(PANEL_ID);
    if (!p) { p = document.createElement("div"); p.id = PANEL_ID; document.body.appendChild(p); }
    p.innerHTML = '<div class="hd"><b>NailVesta 促销巡检</b><button title="关闭" data-act="close">×</button></div><div class="bd">' + html + "</div>";
    p.querySelector('[data-act="close"]').onclick = function () { p.remove(); var hl = document.getElementById(STYLE_ID + "-hl"); if (hl) hl.remove(); };
    return p;
  }

  /* ───── 找表格 ───── */
  function findBody() {
    var sw = document.querySelector('button[role="switch"][data-prefill-id^="sku_in_promotion_switch__"]');
    var rowEl = sw ? sw.closest(".theme-arco-table-body") : null;
    if (rowEl) return rowEl;
    var bodies = Array.prototype.slice.call(document.querySelectorAll(".theme-arco-table-body"));
    for (var i = 0; i < bodies.length; i++) { if (bodies[i].querySelector('[id^="row-"]')) return bodies[i]; }
    return null;
  }

  /* ───── 读一屏 ───── */
  function harvest(body, store) {
    var blocks = body.querySelectorAll(".theme-arco-table-tr-custom-expand-row");
    Array.prototype.forEach.call(blocks, function (b) {
      var head = b.querySelector('.theme-arco-table-tr[id^="row-"]');
      if (!head) return;
      var pid = head.id.replace("row-", "");
      if (!/^\d{10,}$/.test(pid)) return;
      var P = store.products[pid] || (store.products[pid] = { pid: pid, name: "", total: null, top: null });
      if (P.top === null) P.top = body.scrollTop;
      if (!P.name) {
        var t = txt(head).replace(/ID\s*:.*$/, "").trim();
        P.name = t.slice(0, 90);
      }
      var m = txt(b).match(/(\d+)\s*SKUs?/i);
      if (m) P.total = +m[1];
    });
    var sws = body.querySelectorAll('button[role="switch"][data-prefill-id^="sku_in_promotion_switch__"]');
    Array.prototype.forEach.call(sws, function (sw) {
      var ids = sw.getAttribute("data-prefill-id").split("__");
      var pid = ids[1], sid = ids[2];
      var row = sw.closest(".theme-arco-table-tr");
      if (!row) return;
      var cells = row.querySelectorAll(".theme-arco-table-td");
      var name = txt(row.querySelector(".pl-40")) || (cells[1] ? txt(cells[1]) : "");
      var rt = txt(row);
      var dm = rt.match(/\$\s*([\d,.]+)\s*\((\d+)%\s*off\)/i);
      var om = rt.match(/\$\s*([\d,.]+)/);
      var key = pid + "_" + sid;
      store.skus[key] = {
        key: key, pid: pid, sid: sid, rowId: row.id, name: name, style: styleOf(name), size: sizeOf(name),
        orig: om ? om[1] : "", deal: dm ? dm[1] : "", pct: dm ? +dm[2] : null,
        on: sw.getAttribute("aria-checked") === "true", top: body.scrollTop
      };
      if (!store.products[pid]) store.products[pid] = { pid: pid, name: "", total: null, top: body.scrollTop };
    });
  }
  function clickExpands(body) {
    var n = 0;
    Array.prototype.forEach.call(body.querySelectorAll('[data-uid^="expandrow"]'), function (el) {
      var t = txt(el);
      if (/collapse|收起/i.test(t)) return;
      if (el.getAttribute("data-nv-clicked")) return;
      el.setAttribute("data-nv-clicked", "1");
      el.click(); n++;
    });
    return n;
  }
  function loadingVisible(body) {
    var sp = body.querySelectorAll(".theme-m4b-loading,.theme-arco-spin-loading");
    for (var i = 0; i < sp.length; i++) {
      var r = sp[i].getBoundingClientRect(), br = body.getBoundingClientRect();
      if (r.height > 0 && r.bottom > br.top && r.top < br.bottom) return true;
    }
    return false;
  }
  function nextPageBtn() {
    var b = document.querySelector(".theme-arco-table-pagination .theme-arco-pagination-item-next");
    if (b && !/disabled/.test(b.className)) return b;
    return null;
  }

  async function collect(onProgress) {
    var store = { products: {}, skus: {}, pages: 1 };
    var body = findBody();
    if (!body) return null;
    for (var page = 1; page <= 20; page++) {
      body.scrollTop = 0; await sleep(500);
      var stable = 0, lastCount = -1, guard = 0;
      while (guard++ < 600) {
        clickExpands(body);
        await sleep(250);
        harvest(body, store);
        var waited = 0;
        while (loadingVisible(body) && waited < 8000) { await sleep(300); waited += 300; harvest(body, store); }
        var count = Object.keys(store.skus).length;
        var atBottom = body.scrollTop + body.clientHeight >= body.scrollHeight - 4;
        if (onProgress) onProgress(count, Math.min(99, Math.round(100 * (body.scrollTop + body.clientHeight) / Math.max(1, body.scrollHeight))));
        if (atBottom) {
          if (count === lastCount && !loadingVisible(body)) { if (++stable >= 3) break; } else stable = 0;
          lastCount = count;
          await sleep(400);
        } else {
          body.scrollTop = body.scrollTop + Math.max(120, Math.floor(body.clientHeight * 0.7));
        }
      }
      var nx = nextPageBtn();
      if (!nx) break;
      nx.click(); store.pages++; await sleep(1500);
      body = findBody() || body;
    }
    return store;
  }

  /* ───── 核对 ───── */
  /* 图册：款式英文名称 → [名称, 上架状态, 加入 Secret Collection 时间(毫秒) 或 null] */
  function catIndex(cat) {
    var idx = {};
    (cat && cat.items || []).forEach(function (it) { idx[norm(it[0])] = { name: it[0], status: it[1], t: it[2] }; });
    return idx;
  }
  /* 这一款现在该不该 5 折：yes / no / unknown（图册找不到、待下架没填时间） */
  function verdict(idx, style, now) {
    var c = idx[norm(style)];
    if (!c) return { v: "unknown", why: "notfound" };
    if (c.status !== "待下架") return { v: "no", c: c, why: "status" };
    if (c.t === null || c.t === undefined) return { v: "unknown", c: c, why: "notime" };
    if (c.t <= now) return { v: "yes", c: c };
    return { v: "no", c: c, why: "later" };
  }
  function check(store, cat) {
    var idx = catIndex(cat), now = Date.now();
    var issues = [];
    var byPid = {};
    Object.keys(store.skus).forEach(function (k) { var s = store.skus[k]; s.vd = verdict(idx, s.style, now); (byPid[s.pid] = byPid[s.pid] || []).push(s); });
    var normalOf = {};
    Object.keys(byPid).forEach(function (pid) {
      var cnt = {};
      byPid[pid].forEach(function (s) { if (s.pct !== null && s.vd.v === "no" && s.pct !== 50) cnt[s.pct] = (cnt[s.pct] || 0) + 1; });
      var best = null;
      Object.keys(cnt).forEach(function (p) { if (best === null || cnt[p] > cnt[best]) best = p; });
      normalOf[pid] = best === null ? null : +best;
    });
    Object.keys(byPid).forEach(function (pid) {
      var list = byPid[pid];
      var styles = {};
      list.forEach(function (s) { (styles[s.style] = styles[s.style] || []).push(s); });
      list.forEach(function (s) {
        var vd = s.vd, c = vd.c;
        if (!s.on) issues.push({ lv: "r", kind: "开关关了", s: s, msg: "Action 开关是关的（这个 SKU 现在没在打折）" });
        if (s.pct === null) { issues.push({ lv: "r", kind: "没设折扣", s: s, msg: "读不到活动价" }); return; }
        if (vd.v === "yes" && s.pct !== 50)
          issues.push({ lv: "r", kind: "应该 5 折", s: s, msg: "待下架，" + fmtDate(c.t) + " 起 5 折；现在是 " + s.pct + "% off，应该 50% off" });
        else if (vd.v === "no" && s.pct === 50 && vd.why === "later")
          issues.push({ lv: "r", kind: "还没到 5 折时间", s: s, msg: "待下架，但 " + fmtDate(c.t) + " 才开始 5 折；现在已经是 50% off" });
        else if (vd.v === "no" && s.pct === 50)
          issues.push({ lv: "r", kind: "不该 5 折", s: s, msg: "图册状态是「" + c.status + "」，不是待下架；现在是 50% off" });
        else if (vd.v === "no" && normalOf[pid] !== null && s.pct !== normalOf[pid])
          issues.push({ lv: "r", kind: "和本链正常折扣不一样", s: s, msg: "现在 " + s.pct + "% off，这个链接正常是 " + normalOf[pid] + "% off" });
        else if (vd.why === "notfound")
          issues.push({ lv: "y", kind: "图册里找不到", s: s, msg: "图册「款式英文名称」里没有这个名字，没法判断该不该 5 折（现在 " + s.pct + "% off）" });
        else if (vd.why === "notime")
          issues.push({ lv: "y", kind: "待下架但没填时间", s: s, msg: "图册里是待下架，但没填【新】加入 Secret Collection 时间（现在 " + s.pct + "% off）" });
      });
      Object.keys(styles).forEach(function (st) {
        var ps = {}; styles[st].forEach(function (s) { if (s.pct !== null) ps[s.pct] = 1; });
        if (Object.keys(ps).length > 1)
          issues.push({ lv: "r", kind: "同一款尺码折扣不一样", s: styles[st][0], style: st,
            msg: styles[st].map(function (s) { return (s.size || s.name) + " " + s.pct + "%"; }).join(" / ") });
      });
    });
    var missing = [];
    Object.keys(store.products).forEach(function (pid) {
      var P = store.products[pid], got = (byPid[pid] || []).length;
      if (P.total !== null && got < P.total) missing.push({ P: P, got: got });
      if (P.total === null && got === 0) missing.push({ P: P, got: 0 });
    });
    return { issues: issues, missing: missing, normalOf: normalOf, byPid: byPid };
  }

  /* ───── 显示 ───── */
  function highlight(issues) {
    var old = document.getElementById(STYLE_ID + "-hl"); if (old) old.remove();
    var rules = [];
    issues.forEach(function (it) {
      var id = it.s.rowId; if (!id) return;
      var c = it.lv === "r" ? "#FDE2E0" : "#FFF1DB";
      rules.push('[id="' + id + '"]{background:' + c + ' !important;box-shadow:inset 4px 0 0 ' + (it.lv === "r" ? "#D9534F" : "#E9A23B") + "}");
      rules.push('[id="' + id + '"] .theme-arco-table-td{background:transparent !important}');
    });
    var s = document.createElement("style"); s.id = STYLE_ID + "-hl"; s.textContent = rules.join("\n"); document.head.appendChild(s);
  }
  function jump(it) {
    var body = findBody(); if (!body) return;
    body.scrollTop = Math.max(0, (it.s.top || 0));
    setTimeout(function () {
      var el = document.getElementById(it.s.rowId);
      if (el) { el.scrollIntoView({ block: "center" }); el.animate([{ outline: "3px solid #B4305F" }, { outline: "3px solid transparent" }], { duration: 1600 }); }
    }, 350);
  }
  function plainReport(act, store, res) {
    var lines = ["【促销巡检】" + act + " · " + fmtTime(Date.now()),
      "读到 " + Object.keys(store.products).length + " 个链接、" + Object.keys(store.skus).length + " 个 SKU"];
    if (!res.issues.length && !res.missing.length) lines.push("全部正确 ✅");
    res.missing.forEach(function (m) { lines.push("⚠️ 没读全：" + (m.P.name || m.P.pid) + "（读到 " + m.got + (m.P.total !== null ? " / " + m.P.total : "") + "）"); });
    res.issues.forEach(function (it) {
      var P = store.products[it.s.pid] || {};
      lines.push((it.lv === "r" ? "❌ " : "⚠️ ") + it.kind + "｜" + (P.name || it.s.pid).slice(0, 40) + "｜" + (it.style || it.s.name) + "｜" + it.msg);
    });
    return lines.join("\n");
  }
  function catBox(cat) {
    if (!cat) return "";
    var age = Date.now() - cat.made, now = Date.now(), n = 0;
    cat.items.forEach(function (it) { if (it[1] === "待下架" && it[2] !== null && it[2] <= now) n++; });
    return '<div class="box ' + (age > 24 * 3600e3 ? "warn" : "ok") + ' muted">图册名单：现在该 5 折的 ' + n + " 款（图册 " + cat.items.length + " 款）<br>来自「" + esc(cat.src || "产品图册") + "」，" + fmtTime(cat.made) + " 复制" +
      (age > 24 * 3600e3 ? '<br><b class="warn">名单超过一天了：图册有改动的话，去中台「促销巡检」页重新复制，再点「换图册名单」</b>' : "") + "</div>";
  }
  function show(act, store, res, cat) {
    var nP = Object.keys(store.products).length, nS = Object.keys(store.skus).length;
    var r = res.issues.filter(function (i) { return i.lv === "r"; }).length, y = res.issues.length - r;
    var h = "";
    h += '<div class="muted">' + esc(act) + " · " + fmtTime(Date.now()) + "</div>";
    if (!r && !y && !res.missing.length) h += '<div class="big ok">✅ 全部正确</div>';
    else h += '<div class="big ' + (r || res.missing.length ? "bad" : "warn") + '">' + (r ? r + " 处要改" : "") + (r && y ? "，" : "") + (y ? y + " 处请确认" : "") + (!r && !y ? "没读全，见下面" : "") + "</div>";
    h += '<div class="muted">读到 ' + nP + " 个链接、" + nS + " 个 SKU" + (store.pages > 1 ? "（共 " + store.pages + " 页）" : "") + "</div>";
    Object.keys(res.byPid).forEach(function (pid) {
      var P = store.products[pid] || {};
      h += '<div class="muted">· ' + esc((P.name || pid).slice(0, 34)) + "：" + res.byPid[pid].length + (P.total !== null && P.total !== undefined ? " / " + P.total : "") + " 个，正常折扣 " + (res.normalOf[pid] === null ? "—" : res.normalOf[pid] + "%") + "</div>";
    });
    h += catBox(cat);
    if (res.missing.length) {
      h += '<div class="box bad"><b>⚠️ 没读全</b>（页面没加载完，结果不完整，请再点一次书签）<br>';
      res.missing.forEach(function (m) { h += esc((m.P.name || m.P.pid).slice(0, 40)) + "：读到 " + m.got + (m.P.total !== null ? " / " + m.P.total : "") + "<br>"; });
      h += "</div>";
    }
    /* 同一链接、同一款、同一种问题的几个尺码并成一行：Glazed Ballet（L / M / S） */
    var groups = {}, merged = {};
    res.issues.forEach(function (it, i) {
      var mk = it.kind + "|" + it.s.pid + "|" + (it.style || it.s.style) + "|" + it.msg;
      if (merged[mk]) { merged[mk].sizes.push(it.s.size || it.s.name); return; }
      merged[mk] = { i: i, sizes: [it.s.size || it.s.name] };
      (groups[it.kind] = groups[it.kind] || []).push(merged[mk]);
    });
    var order = ["开关关了", "应该 5 折", "不该 5 折", "还没到 5 折时间", "和本链正常折扣不一样", "同一款尺码折扣不一样", "没设折扣", "图册里找不到", "待下架但没填时间"];
    order.forEach(function (k) {
      if (!groups[k]) return;
      h += '<div class="grp">' + k + "（" + groups[k].length + " 款）</div>";
      groups[k].forEach(function (g) {
        var it = res.issues[g.i], P = store.products[it.s.pid] || {};
        var label = it.style ? it.style : (it.s.style + (g.sizes.join("") ? "（" + g.sizes.join(" / ") + "）" : ""));
        h += '<div class="it" data-i="' + g.i + '"><i class="' + it.lv + '"></i><div><b>' + esc(label) + '</b> <span class="muted">' + esc((P.name || "").slice(0, 26)) + "</span><br>" + esc(it.msg) + "</div></div>";
      });
    });
    h += '<div class="btns"><button class="pri" data-act="copy">复制问题清单</button><button data-act="again">重新巡检</button><button data-act="newcat">换图册名单</button></div>';
    h += '<div class="muted" style="margin-top:8px">点清单里的一行会跳到那个 SKU。改完点「重新巡检」确认。v' + VER + "</div>";
    var p = panel(h);
    Array.prototype.forEach.call(p.querySelectorAll(".it"), function (el) { el.onclick = function () { jump(res.issues[+el.getAttribute("data-i")]); }; });
    p.querySelector('[data-act="copy"]').onclick = function () {
      var t = plainReport(act, store, res);
      (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).then(function () { alert("已复制，可以直接粘贴到 Lark。"); }, function () { prompt("复制下面这段：", t); });
    };
    p.querySelector('[data-act="again"]').onclick = function () { p.remove(); main(); };
    p.querySelector('[data-act="newcat"]').onclick = function () { p.remove(); main(true); };
    highlight(res.issues);
  }

  /* 第一次用 / 换名单：粘贴中台「促销巡检」页复制的图册名单 */
  function askCatalog(old) {
    return new Promise(function (resolve) {
      var p = panel('<div class="big">' + (old ? "换图册名单" : "先放进图册名单") + "</div>" +
        '<div>该不该 5 折以产品图册为准。请先在中台工作台「促销巡检」页上传今天的产品图册，点「复制图册名单」，再回到这里：</div>' +
        '<div class="btns"><button class="pri" data-act="clip">从剪贴板读取</button></div>' +
        '<div class="muted" style="margin:8px 0 4px">读不了剪贴板的话，在下面框里按 ' + (/Mac/i.test(navigator.platform) ? "Cmd+V" : "Ctrl+V") + ' 粘贴：</div>' +
        '<textarea id="nv-cat-in" style="width:100%;height:70px;font-size:11px;border:1px solid #E7D2D9;border-radius:8px"></textarea>' +
        '<div class="btns"><button data-act="save">保存并开始巡检</button>' + (old ? '<button data-act="keep">不换，用原来的</button>' : "") + "</div>" +
        '<div class="muted" id="nv-cat-err"></div>');
      function take(text) {
        try { var o = parseCat(text); saveCat(o); resolve(o); }
        catch (e) { p.querySelector("#nv-cat-err").innerHTML = '<b class="bad">这不是图册名单：请在中台「促销巡检」页点「复制图册名单」后再粘贴。</b>'; }
      }
      p.querySelector('[data-act="clip"]').onclick = function () {
        if (!navigator.clipboard || !navigator.clipboard.readText) { p.querySelector("#nv-cat-err").textContent = "这个浏览器不能直接读剪贴板，请粘贴到下面框里。"; return; }
        navigator.clipboard.readText().then(take, function () { p.querySelector("#nv-cat-err").textContent = "浏览器没允许读剪贴板，请粘贴到下面框里。"; });
      };
      p.querySelector('[data-act="save"]').onclick = function () { take(p.querySelector("#nv-cat-in").value); };
      if (old) p.querySelector('[data-act="keep"]').onclick = function () { resolve(old); };
    });
  }

  async function main(changeCat) {
    if (window.__nvPromoRunning) return;
    window.__nvPromoRunning = true;
    try {
      var act = activityName();
      if (!findBody()) {
        panel('<div class="big bad">这一页找不到活动商品表</div><div>请在 TikTok Shop 后台打开一个 Flash Sale 活动的详情 / 编辑页（能看到 Product name、Deal price、Action 那张表），再点书签。</div>');
        return;
      }
      var cat = loadCat();
      if (!cat || changeCat) cat = await askCatalog(cat);
      var p = panel('<div class="muted">' + esc(act) + '</div><div class="big">正在读取…</div><div class="bar"><i style="width:2%"></i></div><div class="muted" id="nv-prog">自动展开、滚动加载中，请不要动页面</div>');
      var store = await collect(function (n, pct) {
        var bar = p.querySelector(".bar i"); if (bar) bar.style.width = pct + "%";
        var pg = p.querySelector("#nv-prog"); if (pg) pg.textContent = "已读到 " + n + " 个 SKU…请不要动页面";
      });
      if (!store || !Object.keys(store.skus).length) { panel('<div class="big bad">没读到任何 SKU</div><div>页面可能还没加载完，等几秒再点一次书签。</div>'); return; }
      show(act, store, check(store, cat), cat);
    } catch (e) {
      panel('<div class="big bad">出错了</div><div class="muted">' + esc(e && e.stack || e) + "</div><div>请截图发给中台。</div>");
    } finally {
      window.__nvPromoRunning = false;
    }
  }
  main();
})();
