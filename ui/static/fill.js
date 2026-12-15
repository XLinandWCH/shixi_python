(function (SX) {
  "use strict";
  var $ = SX.$;
  var toast = SX.toast;
  var state = SX.state;
  var KIND_NAME = SX.KIND_NAME;
  var KIND_ORDER = SX.KIND_ORDER;
  var MIN_WORDS = SX.MIN_WORDS;

  function bindPickers() {
    ["student-picker", "kind-picker"].forEach(function (id) {
      var picker = $(id);
      var button = picker && picker.querySelector(".picker-btn");
      if (!picker || !button) { return; }
      button.addEventListener("click", function (event) {
        event.stopPropagation();
        picker.classList.toggle("open");
      });
      picker.querySelector(".picker-panel").addEventListener("click", function (event) {
        event.stopPropagation();
      });
    });
    document.addEventListener("click", function () {
      document.querySelectorAll(".picker.open").forEach(function (item) {
        item.classList.remove("open");
      });
    });
    var panel = $("kind-panel");
    if (panel) {
      panel.querySelectorAll("input").forEach(function (box) {
        box.addEventListener("change", SX.updateKindBtn);
      });
    }
    SX.updateKindBtn();
  }

  function openAdd() {
    $("add-msg").textContent = "";
    $("add-account").value = "";
    $("add-password").value = "";
    $("add-modal").hidden = false;
    $("add-account").focus();
  }

  async function saveAdd() {
    var account = $("add-account").value.trim();
    var password = $("add-password").value;
    var message = $("add-msg");
    if (!account) { message.textContent = "请填写账号（学号）"; return; }
    if (!password) { message.textContent = "请填写平台登录密码"; return; }
    message.textContent = "正在登录并读取学籍、实习计划信息…";
    var data = await SX.request("/api/students", {
      method: "POST",
      body: JSON.stringify({ account: account, password: password })
    });
    if (data && data.ok) {
      $("add-modal").hidden = true;
      toast("已保存：" + data.student.name);
      SX.loadStudents();
    } else if (data) {
      message.textContent = data.error || "添加失败";
    }
  }

  function bindAddModal() {
    $("add-open").addEventListener("click", openAdd);
    $("add-cancel").addEventListener("click", function () { $("add-modal").hidden = true; });
    $("add-ok").addEventListener("click", saveAdd);
    $("add-password").addEventListener("keydown", function (event) {
      if (event.key === "Enter") { saveAdd(); }
    });
  }

  function openDelete() {
    var select = $("delete-select");
    select.innerHTML = state.students.length ? state.students.map(function (student) {
      return '<option value="' + SX.esc(student.account) + '">' +
        SX.esc(student.student_id) + " : " + SX.esc(student.name) + "</option>";
    }).join("") : '<option value="">暂无可删除的学生</option>';
    $("delete-msg").textContent = "";
    $("delete-modal").hidden = false;
  }

  async function doDelete() {
    var account = $("delete-select").value;
    if (!account) { $("delete-msg").textContent = "暂无可删除的学生"; return; }
    var data = await SX.request("/api/students/delete", {
      method: "POST",
      body: JSON.stringify({ account: account })
    });
    if (data && data.ok) {
      $("delete-modal").hidden = true;
      toast("已删除：" + (data.student.name || account));
      SX.loadStudents();
    } else if (data) {
      $("delete-msg").textContent = data.error || "删除失败";
    }
  }

  function bindDeleteModal() {
    $("delete-open").addEventListener("click", openDelete);
    $("delete-cancel").addEventListener("click", function () { $("delete-modal").hidden = true; });
    $("delete-ok").addEventListener("click", doDelete);
  }

  function askManual(kinds) {
    return new Promise(function (resolve) {
      var modal = $("modal");
      var body = $("modal-body");
      body.innerHTML = kinds.map(function (kind) {
        return '<label class="block"><span>' + KIND_NAME[kind] + "内容（不少于 " + MIN_WORDS +
          ' 字）</span><textarea data-kind="' + kind + '" rows="6"></textarea></label>';
      }).join("");
      $("modal-hint").textContent = "";
      modal.hidden = false;
      $("modal-cancel").onclick = function () { modal.hidden = true; resolve(null); };
      $("modal-ok").onclick = function () {
        var payload = {};
        var short = "";
        body.querySelectorAll("textarea").forEach(function (area) {
          var text = area.value.trim();
          payload[area.dataset.kind] = text;
          if (text.length < MIN_WORDS && !short) { short = KIND_NAME[area.dataset.kind]; }
        });
        if (short) { $("modal-hint").textContent = short + "内容不足 " + MIN_WORDS + " 字"; return; }
        modal.hidden = true;
        resolve(payload);
      };
    });
  }

  async function readStream(resp) {
    var reader = resp.body.getReader();
    var decoder = new TextDecoder("utf-8");
    var buffer = "";
    while (true) {
      var result = await reader.read();
      if (result.done) { break; }
      buffer += decoder.decode(result.value, { stream: true });
      var index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        var block = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        var line = block.split("\n").filter(function (item) { return item.indexOf("data: ") === 0; })[0];
        if (!line) { continue; }
        try { handleEvent(JSON.parse(line.slice(6))); } catch (err) { /* 忽略坏行 */ }
      }
    }
  }

  function handleEvent(event) {
    if (event.type === "start") {
      SX.setActive(event.account, event.kind, true);
    } else if (event.type === "saved") {
      SX.applyCounts(event.account, event.counts);
      SX.setActive(event.account, event.kind, false);
      if (!event.ok) { toast("提交失败：" + event.error); }
    } else if (event.type === "error") {
      toast(event.message);
    }
  }

  async function startFill() {
    if (state.running) { return; }
    var accounts = state.selected.slice();
    var kinds = KIND_ORDER.filter(SX.kindChecked);
    if (!accounts.length) { toast("请先选择学生"); return; }
    if (!kinds.length) { toast("请选择日志类型"); return; }
    var mode = $("mode").value;
    var contents = mode === "manual" ? await askManual(kinds) : {};
    if (!contents) { return; }

    state.running = true;
    $("start-btn").disabled = true;
    try {
      var resp = await fetch("/api/fill", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: mode, students: accounts, kinds: kinds, contents: contents })
      });
      if (resp.status === 401) { window.location.href = "/login"; return; }
      if (!resp.ok || !resp.body) {
        var failed = await resp.json();
        toast(failed.error || "填写请求失败");
        return;
      }
      await readStream(resp);
      toast("填写任务结束");
    } catch (err) {
      toast("网络异常：" + err.message);
    } finally {
      state.running = false;
      $("start-btn").disabled = false;
      SX.loadStudents();
    }
  }

  function init() {
    bindPickers();
    bindAddModal();
    bindDeleteModal();
    $("start-btn").addEventListener("click", startFill);
    $("refresh-btn").addEventListener("click", async function () {
      await SX.loadStudents();
      toast("列表已刷新");
    });
  }

  if ($("start-btn")) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }
})(window.SX);
