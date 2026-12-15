window.SX = (function () {
  "use strict";
  var KIND_NAME = { monthly: "月报", weekly: "周报", daily: "日报" };
  var KIND_ORDER = ["monthly", "weekly", "daily"];
  var KIND_CAP = { monthly: 6, weekly: 8, daily: 20 };
  var MIN_WORDS = 400;
  var state = { students: [], selected: [], running: false };

  function $(id) { return document.getElementById(id); }

  function kindChecked(kind) {
    var box = document.querySelector('#kind-panel input[value="' + kind + '"]');
    return !!(box && box.checked);
  }

  function updateStudentBtn() {
    var button = $("student-btn");
    if (button) {
      button.textContent = state.selected.length ? "已选 " + state.selected.length + " 人" : "请选择学生";
    }
  }

  function updateKindBtn() {
    var picked = KIND_ORDER.filter(kindChecked).map(function (kind) { return KIND_NAME[kind]; });
    var button = $("kind-btn");
    if (button) { button.textContent = picked.length ? picked.join(" / ") : "请选择日志类型"; }
  }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function toast(text) {
    var box = $("toast");
    if (!box) { return; }
    box.textContent = text;
    box.hidden = false;
    window.clearTimeout(toast.timer);
    toast.timer = window.setTimeout(function () { box.hidden = true; }, 2600);
  }

  async function request(url, options) {
    options = options || {};
    options.headers = { "Content-Type": "application/json" };
    var resp = await fetch(url, options);
    if (resp.status === 401) { window.location.href = "/login"; return null; }
    return resp.json();
  }

  function bindLogin() {
    var form = $("login-form");
    if (!form) { return; }
    form.addEventListener("submit", async function (event) {
      event.preventDefault();
      var data = await request("/api/login", {
        method: "POST",
        body: JSON.stringify({ account: form.account.value.trim(), password: form.password.value })
      });
      if (data && data.ok) { window.location.href = data.redirect || "/"; }
      else { $("login-error").textContent = (data && data.error) || "登录失败"; }
    });
  }

  async function loadStudents() {
    var data = await request("/api/students");
    if (!data || !data.ok) { return; }
    state.students = data.students || [];
    state.selected = state.selected.filter(function (account) {
      return state.students.some(function (student) { return student.account === account; });
    });
    renderPicker();
    renderRows();
  }

  function renderPicker() {
    var panel = $("student-panel");
    if (!panel) { return; }
    panel.innerHTML = state.students.length ? state.students.map(function (student) {
      var checked = state.selected.indexOf(student.account) >= 0 ? " checked" : "";
      return '<label class="check"><input type="checkbox" value="' + esc(student.account) + '"' + checked + ">" +
        esc(student.student_id) + " : " + esc(student.name) + "</label>";
    }).join("") : '<p class="muted">暂无学生，请先添加</p>';
    panel.querySelectorAll("input").forEach(function (box) {
      box.addEventListener("change", function () {
        var index = state.selected.indexOf(box.value);
        if (box.checked && index < 0) { state.selected.push(box.value); }
        if (!box.checked && index >= 0) { state.selected.splice(index, 1); }
        updateStudentBtn();
        renderRows();
      });
    });
    updateStudentBtn();
  }

  function bar(count, kind) {
    if (!count) { return '<span class="zero">0</span>'; }
    var percent = Math.min(100, Math.round((count / (KIND_CAP[kind] || 10)) * 100));
    return '<div class="bar" style="--pct:' + percent + '%"><i></i><span>' + count + "</span></div>";
  }

  function renderRows() {
    var body = $("rows");
    if (!body) { return; }
    body.innerHTML = state.students.length ? state.students.map(function (student, index) {
      var counts = student.counts || {};
      var picked = state.selected.indexOf(student.account) >= 0 ? ' class="picked"' : "";
      var active = student.active_kinds || [];
      var dot = student.active ? " has-dot" : "";
      return "<tr" + picked + "><td>" + (index + 1) + "</td><td>" + esc(student.name) + "</td><td>" +
        esc(student.student_id) + "</td><td>" + esc(student.class_name) + "</td>" +
        KIND_ORDER.map(function (kind) {
          if (active.indexOf(kind) >= 0) {
            return '<td class="cell"><span class="running">进行中...</span></td>';
          }
          return '<td class="cell">' + bar(counts[kind] || 0, kind) + "</td>";
        }).join("") +
        '<td><a class="link log-link' + dot + '" target="_blank" href="/logs?student=' +
        encodeURIComponent(student.student_id) + '">查看</a></td></tr>';
    }).join("") : '<tr><td colspan="8" class="empty">暂无学生，请在上方添加</td></tr>';
    var total = state.students.reduce(function (sum, student) {
      var counts = student.counts || {};
      return sum + (counts.monthly || 0) + (counts.weekly || 0) + (counts.daily || 0);
    }, 0);
    var summary = $("summary");
    if (summary) { summary.textContent = "共 " + state.students.length + " 名学生，累计提交 " + total + " 篇"; }
  }

  function applyCounts(account, counts) {
    state.students.forEach(function (student) {
      if (student.account === account && counts) { student.counts = counts; }
    });
    renderRows();
  }

  function setActive(account, kind, active) {
    state.students.forEach(function (student) {
      if (student.account !== account) { return; }
      var kinds = (student.active_kinds || []).filter(function (item) { return item !== kind; });
      if (active) { kinds.push(kind); }
      student.active_kinds = kinds;
      student.active = kinds.length > 0;
    });
    renderRows();
  }

  function bindProgress() {
    var card = $("progress-card");
    if (!card) { return; }
    var student = card.dataset.student || "";
    var timer = window.setInterval(check, 2000);
    function check() {
      fetch("/api/progress?student=" + encodeURIComponent(student)).then(function (resp) {
        return resp.json();
      }).then(function (data) {
        if (!data || !data.ok) { return; }
        var info = data.progress || {};
        if (info.active) {
          card.hidden = false;
          $("progress-stage").textContent =
            (info.kind_name ? info.kind_name + " · " : "") + (info.stage || "进行中");
          $("progress-text").textContent = info.text || "正在生成内容…";
          $("progress-text").scrollTop = $("progress-text").scrollHeight;
        } else if (!card.hidden) {
          window.clearInterval(timer);
          card.hidden = true;
          window.location.reload();
        }
      }).catch(function () {});
    }
    check();
  }

  function startPolling() {
    window.setInterval(function () {
      if (document.hidden || state.running) { return; }
      loadStudents();
    }, 4000);
  }

  function bindCopy() {
    var button = $("copy-log");
    if (!button) { return; }
    button.addEventListener("click", async function () {
      var resp = await fetch("/api/logs/text?student=" + encodeURIComponent(button.dataset.student || ""));
      var text = await resp.text();
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(text);
        } else {
          var area = document.createElement("textarea");
          area.value = text;
          document.body.appendChild(area);
          area.select();
          document.execCommand("copy");
          document.body.removeChild(area);
        }
        toast("日志已复制到剪贴板");
      } catch (err) {
        toast("复制失败，请手动选择表格文字");
      }
    });
  }

  function init() {
    bindLogin();
    bindCopy();
    bindProgress();
    if ($("rows")) {
      loadStudents();
      startPolling();
    }
  }

  document.addEventListener("DOMContentLoaded", init);

  return {
    $: $,
    esc: esc,
    toast: toast,
    request: request,
    kindChecked: kindChecked,
    updateStudentBtn: updateStudentBtn,
    updateKindBtn: updateKindBtn,
    loadStudents: loadStudents,
    renderRows: renderRows,
    applyCounts: applyCounts,
    setActive: setActive,
    state: state,
    KIND_NAME: KIND_NAME,
    KIND_ORDER: KIND_ORDER,
    MIN_WORDS: MIN_WORDS
  };
})();
