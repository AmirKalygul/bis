/* FitnessIT · KBTU — интерактив без внешних библиотек.
   Конфетти, сундук, анимации, живой поиск друзей, мессенджер, счётчики, подсказки на графиках, оплата. */
(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var finePointer = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  var T = {};
  try { T = JSON.parse(($("#i18n-data") || {}).textContent || "{}"); } catch (e) {}
  function t(key, vars) {
    var s = T[key] || key;
    if (vars) Object.keys(vars).forEach(function (k) { s = s.split("{" + k + "}").join(vars[k]); });
    return s;
  }
  var token = ($('meta[name="csrf-token"]') || {}).content;
  function api(url, opts) {
    opts = opts || {};
    opts.credentials = "same-origin";
    opts.headers = Object.assign({ "Accept": "application/json", "X-CSRFToken": token }, opts.headers || {});
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { j._status = r.status; return j; });
    });
  }

  /* ---------- конфетти на canvas ---------- */
  var canvas = $("#fx"), ctx = canvas && canvas.getContext && canvas.getContext("2d");
  var parts = [], running = false, dpr = Math.min(window.devicePixelRatio || 1, 2);
  var PALETTE = ["#8b5cf6", "#a78bfa", "#e879f9", "#f0abfc", "#fbbf24", "#34d399", "#22d3ee"];
  var GOLD = ["#fde68a", "#fbbf24", "#f59e0b", "#fff7d6", "#fcd34d"];
  function sizeCanvas() { if (!canvas) return; canvas.width = innerWidth * dpr; canvas.height = innerHeight * dpr; }
  sizeCanvas();
  window.addEventListener("resize", sizeCanvas);
  function confetti(n, opt) {
    if (!ctx || reduced) return;
    opt = opt || {};
    var colors = opt.gold ? GOLD : PALETTE;
    for (var i = 0; i < (n || 120); i++) {
      var burst = opt.x != null;
      var ang = burst ? Math.random() * Math.PI * 2 : 0, sp = burst ? 4 + Math.random() * 9 : 0;
      parts.push({
        x: (burst ? opt.x : Math.random() * innerWidth) * dpr,
        y: (burst ? opt.y : -20 - Math.random() * innerHeight * .3) * dpr,
        vx: (burst ? Math.cos(ang) * sp : (Math.random() - .5) * 3) * dpr,
        vy: (burst ? Math.sin(ang) * sp - 6 : 2 + Math.random() * 3) * dpr,
        r: Math.random() * Math.PI, vr: (Math.random() - .5) * .35,
        w: (6 + Math.random() * 6) * dpr, h: (3 + Math.random() * 5) * dpr,
        c: colors[i % colors.length], round: Math.random() < .3, life: 1
      });
    }
    if (!running) { running = true; requestAnimationFrame(loop); }
  }
  function loop() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    for (var i = parts.length - 1; i >= 0; i--) {
      var p = parts[i];
      p.vy += .18 * dpr; p.vx *= .99; p.vy *= .99; p.x += p.vx; p.y += p.vy; p.r += p.vr;
      if (p.y > canvas.height + 40) { parts.splice(i, 1); continue; }
      ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.r); ctx.fillStyle = p.c;
      if (p.round) { ctx.beginPath(); ctx.arc(0, 0, p.h, 0, Math.PI * 2); ctx.fill(); }
      else ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h * Math.abs(Math.cos(p.r * 2)) + 1);
      ctx.restore();
    }
    if (parts.length) requestAnimationFrame(loop);
    else { running = false; ctx.clearRect(0, 0, canvas.width, canvas.height); }
  }
  function floatXP(text, x, y) {
    var el = document.createElement("div");
    el.className = "xp-float";
    el.textContent = text;
    el.style.left = (x || innerWidth / 2) + "px";
    el.style.top = (y || innerHeight / 2) + "px";
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 1700);
  }

  /* ---------- модалки и меню ---------- */
  function openModal(m) { if (m) m.classList.add("show"); }
  function closeModal(m) { if (m) m.classList.remove("show"); }
  document.addEventListener("click", function (e) {
    var close = e.target.closest("[data-close]");
    if (close) closeModal(close.closest(".modal"));
    else if (e.target.classList && e.target.classList.contains("modal")) closeModal(e.target);
    $$("details.menu[open]").forEach(function (d) { if (!d.contains(e.target)) d.removeAttribute("open"); });
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      $$(".modal.show").forEach(closeModal);
      $$("details.menu[open]").forEach(function (d) { d.removeAttribute("open"); });
    }
  });
  $$("[data-confetti]").forEach(function (el) {
    setTimeout(function () { confetti(170, { gold: el.dataset.confetti === "gold" }); }, 250);
  });

  /* ---------- тема ---------- */
  $$("[data-theme-toggle]").forEach(function (b) {
    b.addEventListener("click", function () {
      var root = document.documentElement;
      var next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      root.setAttribute("data-theme", next);
      try { localStorage.setItem("theme", next); } catch (e) {}
    });
  });

  /* ---------- уведомления ---------- */
  function dismiss(toast) { toast.classList.add("out"); setTimeout(function () { toast.remove(); }, 380); }
  function wireToast(toast) {
    var x = $(".t-x", toast);
    if (x) x.addEventListener("click", function () { dismiss(toast); });
    var ms = toast.classList.contains("error") || toast.classList.contains("limit") ? 9000 : 6000;
    if (!toast.closest(".inline")) {
      var bar = document.createElement("i");
      bar.className = "t-timer";
      bar.style.animationDuration = ms + "ms";
      toast.appendChild(bar);
      var timer = setTimeout(function () { dismiss(toast); }, ms);
      toast.addEventListener("mouseenter", function () { clearTimeout(timer); bar.style.animationPlayState = "paused"; });
    }
  }
  $$(".toast").forEach(wireToast);
  function toast(text, kind) {
    var box = $(".toasts") || document.body.appendChild(Object.assign(document.createElement("div"), { className: "toasts" }));
    var el = document.createElement("div");
    el.className = "toast " + (kind || "info");
    var ico = document.createElement("i");
    ico.className = "t-ico";
    ico.textContent = kind === "error" ? "!" : kind === "success" ? "✓" : "💬";
    var span = document.createElement("span");
    span.textContent = text;
    el.appendChild(ico); el.appendChild(span);
    box.appendChild(el);
    wireToast(el);
  }
  // XP из уведомлений: всплывающая цифра и конфетти
  $$(".toast[data-fx]").forEach(function (f) {
    var r = f.getBoundingClientRect();
    var m = f.textContent.match(/\+(\d+)\s*XP/);
    setTimeout(function () { floatXP(m ? "+" + m[1] + " XP" : "⭐", r.left + r.width / 2, r.top + 20); }, 250);
    if (f.dataset.fx === "levelup") confetti(110);
  });

  /* ---------- анимации появления, счётчики, полоски ---------- */
  $$("[data-stagger]").forEach(function (list) {
    $$(":scope > *", list).forEach(function (el, i) { el.setAttribute("data-reveal", ""); el.style.setProperty("--i", Math.min(i, 12)); });
  });
  function countUp(el) {
    var target = parseFloat(el.dataset.count), dec = (el.dataset.count.split(".")[1] || "").length;
    if (isNaN(target) || reduced) return;
    var start = null, dur = 1100, suffix = el.dataset.suffix || "";
    function step(ts) {
      if (!start) start = ts;
      var k = Math.min(1, (ts - start) / dur), v = target * (1 - Math.pow(1 - k, 3));
      el.textContent = v.toFixed(dec) + suffix;
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }
  var animated = $$("[data-reveal], [data-count], [data-w]");
  if (!("IntersectionObserver" in window) || reduced) {
    animated.forEach(function (el) { el.classList.add("in"); });
  } else {
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        var el = en.target;
        el.classList.add("in");
        if (el.dataset.count) countUp(el);
        io.unobserve(el);
      });
    }, { rootMargin: "0px 0px -6% 0px", threshold: .05 });
    animated.forEach(function (el) { io.observe(el); });
  }

  /* ---------- подсветка карточек и наклон ---------- */
  if (finePointer && !reduced) {
    var raf = 0, lastEv;
    document.addEventListener("pointermove", function (e) {
      lastEv = e;
      if (raf) return;
      raf = requestAnimationFrame(function () {
        raf = 0;
        var card = lastEv.target.closest && lastEv.target.closest(".card, .slot, .friend, .perk, .plan");
        if (card) {
          var r = card.getBoundingClientRect();
          card.style.setProperty("--mx", (lastEv.clientX - r.left) + "px");
          card.style.setProperty("--my", (lastEv.clientY - r.top) + "px");
        }
      });
    }, { passive: true });
    $$(".tilt").forEach(function (el) {
      el.addEventListener("pointermove", function (e) {
        var r = el.getBoundingClientRect(), dx = (e.clientX - r.left) / r.width - .5, dy = (e.clientY - r.top) / r.height - .5;
        el.style.transform = "perspective(900px) rotateX(" + (-dy * 7) + "deg) rotateY(" + (dx * 9) + "deg) translateY(-4px)";
      });
      el.addEventListener("pointerleave", function () { el.style.transform = ""; });
    });
  }

  /* ---------- подсказки на графиках ---------- */
  var tip = $(".tip");
  function showTip(el) {
    if (!tip || !el.dataset.tip) return;
    tip.textContent = "";
    var b = document.createElement("b"); b.textContent = el.dataset.tip; tip.appendChild(b);
    if (el.dataset.tipSub) { var s = document.createElement("small"); s.textContent = el.dataset.tipSub; tip.appendChild(s); }
    var r = el.getBoundingClientRect();
    tip.style.left = Math.min(innerWidth - 80, Math.max(80, r.left + r.width / 2)) + "px";
    tip.style.top = r.top + "px";
    tip.hidden = false;
  }
  function hideTip() { if (tip) tip.hidden = true; }
  $$("[data-tip]").forEach(function (el) {
    el.addEventListener("pointerenter", function () { showTip(el); });
    el.addEventListener("pointerleave", hideTip);
    el.addEventListener("focus", function () { showTip(el); });
    el.addEventListener("blur", hideTip);
  });
  window.addEventListener("scroll", hideTip, { passive: true });

  /* ---------- сундук ---------- */
  var busy = false;
  $$("[data-chest]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (busy) return;
      var modal = $("#chest-modal");
      if (!modal) return;
      var art = $("[data-chest-art]", modal), kicker = $("[data-chest-kicker]", modal),
        title = $("[data-chest-title]", modal), text = $("[data-chest-text]", modal), gold = modal.dataset.gold === "1";
      if (btn.classList.contains("spent") || btn.disabled) {
        art.className = "chest-art";
        title.textContent = t("Сундук пуст");
        text.textContent = t("Сегодня ты уже всё забрал. Новый сундук — завтра.");
        openModal(modal);
        return;
      }
      busy = true;
      art.className = "chest-art shake" + (gold ? " gold-chest" : "");
      $(".chest-lid", art).textContent = "🎁";
      kicker.className = "rarity common";
      kicker.textContent = t("Ежедневный сундук");
      title.textContent = t("Открываем…");
      text.textContent = t("Внутри случайный XP. Шанс на легендарный дроп — {p}%.", { p: gold ? 10 : 5 });
      openModal(modal);
      api("/chest", { method: "POST" }).then(function (d) {
        setTimeout(function () {
          busy = false;
          if (!d.ok) {
            art.className = "chest-art";
            title.textContent = t("Упс");
            text.textContent = d.error || t("Попробуй позже.");
            return;
          }
          var names = { common: t("Обычный дроп"), rare: t("Редкий дроп! 💠"), legendary: t("ЛЕГЕНДАРНЫЙ ДРОП! 🌟") };
          art.className = "chest-art open " + d.rarity + (d.premium ? " gold-chest" : "");
          $(".chest-lid", art).textContent = d.rarity === "legendary" ? "🌟" : d.rarity === "rare" ? "💎" : "✨";
          kicker.className = "rarity " + d.rarity;
          kicker.textContent = names[d.rarity] || "";
          title.textContent = "+" + d.xp + " XP";
          text.textContent = d.levelup
            ? t("Новый уровень: {n} · {name}! 🎉", { n: d.level, name: d.level_name })
            : t("Всего {xp} XP.", { xp: d.total }) + " " + (d.left ? t("Осталось сундуков: {n}.", { n: d.left }) : t("Следующий — завтра."));
          var r = art.getBoundingClientRect();
          floatXP("+" + d.xp + " XP", r.left + r.width / 2, r.top);
          confetti(d.rarity === "common" ? 70 : d.rarity === "rare" ? 140 : 240,
            { x: r.left + r.width / 2, y: r.top + r.height / 2, gold: d.rarity === "legendary" || d.premium });
          $$("[data-xp]").forEach(function (el) { el.textContent = d.total + " XP"; });
          $$("[data-xp-bar]").forEach(function (el) { el.style.setProperty("--w", d.pct + "%"); });
          $$("[data-lvl]").forEach(function (el) { el.textContent = d.level; });
          $$(".chest-btn").forEach(function (b) {
            var em = $(".badge", b);
            if (d.left) { if (em) em.textContent = d.left; }
            else { b.classList.remove("ready"); b.classList.add("spent"); if (em) em.remove(); }
          });
          if (!d.left) {
            $$(".chest-panel [data-chest]").forEach(function (b) { b.disabled = true; b.textContent = t("Завтра 🌙"); b.classList.remove("gold"); b.classList.add("ghost"); });
            $$(".chest-big").forEach(function (el) { el.classList.remove("ready"); });
          }
        }, reduced ? 0 : 1000);
      }).catch(function () {
        busy = false;
        art.className = "chest-art";
        title.textContent = t("Нет связи");
        text.textContent = t("Не удалось открыть сундук. Обнови страницу.");
      });
    });
  });

  /* ---------- формы: без двойной отправки ---------- */
  $$("form").forEach(function (f) {
    // getAttribute, а не f.method: поле <input name="method"> в форме оплаты подменяет это свойство
    if ((f.getAttribute("method") || "").toLowerCase() !== "post" || f.hasAttribute("data-chat") || f.hasAttribute("data-code-form")) return;
    f.addEventListener("submit", function (e) {
      if (f.dataset.sent) { e.preventDefault(); return; }
      f.dataset.sent = "1";
      var b = e.submitter || $("button[type=submit], button:not([type])", f);
      if (b && b.classList.contains("btn")) setTimeout(function () { b.classList.add("loading"); b.disabled = true; }, 0);
      setTimeout(function () { delete f.dataset.sent; if (b) { b.disabled = false; b.classList.remove("loading"); } }, 8000);
    });
  });
  // фильтры расписания применяются сразу
  $$("[data-autosubmit]").forEach(function (f) {
    $$("select, input[type=checkbox]", f).forEach(function (el) {
      el.addEventListener("change", function () { f.requestSubmit ? f.requestSubmit() : f.submit(); });
    });
  });

  /* ---------- пароль: показать и сила ---------- */
  $$("[data-eye]").forEach(function (b) {
    var input = $("input", b.parentNode);
    b.addEventListener("click", function () {
      var show = input.type === "password";
      input.type = show ? "text" : "password";
      b.setAttribute("aria-label", show ? t("Скрыть пароль") : t("Показать пароль"));
      b.classList.toggle("on", show);
    });
  });
  $$("[data-strength]").forEach(function (meter) {
    var input = $("#" + meter.dataset.strength);
    if (!input) return;
    input.addEventListener("input", function () {
      var v = input.value, s = 0;
      if (v.length >= 8) s++;
      if (/[A-ZА-ЯЁ]/.test(v) && /[a-zа-яё]/.test(v)) s++;
      if (/\d/.test(v)) s++;
      if (/[^\wА-Яа-яЁё]/.test(v) || v.length >= 14) s++;
      meter.dataset.s = v ? Math.max(1, s) : 0;
    });
  });

  /* ---------- код из письма: 6 ячеек ---------- */
  var codeBox = $("[data-code-inputs]");
  if (codeBox) {
    var cells = $$("input", codeBox), hidden = $("[data-code-value]"), cform = $("[data-code-form]");
    hidden.name = "code";
    var sent = false, cbtn = $("button[type=submit]", cform);
    // форма уходит ровно один раз: и автоотправка на 6-й цифре, и кнопка, и Enter
    cform.addEventListener("submit", function (e) {
      if (sent || hidden.value.length !== 6) { e.preventDefault(); return; }
      sent = true;
      if (cbtn) { cbtn.disabled = true; cbtn.textContent = t("Проверяем…"); }
    });
    var sync = function () {
      hidden.value = cells.map(function (c) { return c.value; }).join("");
      cells.forEach(function (c) { c.classList.toggle("filled", !!c.value); });
      if (hidden.value.length === 6 && !sent) { cform.requestSubmit ? cform.requestSubmit() : cform.submit(); }
    };
    var fill = function (from, digits) {
      for (var i = 0; i < digits.length && from + i < cells.length; i++) cells[from + i].value = digits[i];
      cells[Math.min(from + digits.length, cells.length - 1)].focus();
      sync();
    };
    cells.forEach(function (c, i) {
      c.addEventListener("input", function () {
        var d = c.value.replace(/\D/g, "");
        c.value = "";
        if (d) fill(i, d.split("")); else sync();
      });
      c.addEventListener("keydown", function (e) {
        if (e.key === "Backspace" && !c.value && i > 0) { cells[i - 1].value = ""; cells[i - 1].focus(); sync(); e.preventDefault(); }
        if (e.key === "ArrowLeft" && i > 0) cells[i - 1].focus();
        if (e.key === "ArrowRight" && i < cells.length - 1) cells[i + 1].focus();
      });
      c.addEventListener("paste", function (e) {
        var txt = (e.clipboardData || window.clipboardData).getData("text").replace(/\D/g, "").slice(0, 6);
        if (txt) { e.preventDefault(); fill(0, txt.split("")); }
      });
      c.addEventListener("focus", function () { c.select(); });
    });
    if ($(".toast.error")) codeBox.classList.add("shake");
  }
  var resend = $("[data-resend]");
  if (resend && +resend.dataset.wait > 0) {
    var left = +resend.dataset.wait;
    var tick = setInterval(function () {
      left -= 1;
      if (left <= 0) { clearInterval(tick); resend.disabled = false; resend.textContent = t("Отправить код ещё раз"); }
      else resend.textContent = t("Отправить снова через {n} с", { n: left });
    }, 1000);
  }

  /* ---------- оплата: живая карта ---------- */
  var card = $("[data-card]");
  if (card) {
    var num = $('[data-in="num"]'), holder = $('[data-in="holder"]'), exp = $('[data-in="exp"]'), cvc = $('[data-in="cvc"]');
    num.addEventListener("input", function () {
      var digits = num.value.replace(/\D/g, "").slice(0, 19);
      num.value = digits.replace(/(.{4})/g, "$1 ").trim();
      $("[data-card-num]").textContent = (digits + "•".repeat(Math.max(0, 16 - digits.length))).replace(/(.{4})/g, "$1 ").trim();
      $("[data-card-brand]").textContent = /^4/.test(digits) ? "VISA" : /^(5[1-5]|2[2-7])/.test(digits) ? "Mastercard" : "CARD";
    });
    holder.addEventListener("input", function () { $("[data-card-holder]").textContent = holder.value.toUpperCase() || "IVAN IVANOV"; });
    exp.addEventListener("input", function (e) {
      var d = exp.value.replace(/\D/g, "").slice(0, 4);
      if (d.length >= 3 || (d.length === 2 && e.inputType !== "deleteContentBackward")) d = d.slice(0, 2) + "/" + d.slice(2);
      exp.value = d;
      $("[data-card-exp]").textContent = d || "ММ/ГГ";
    });
    cvc.addEventListener("input", function () { cvc.value = cvc.value.replace(/\D/g, "").slice(0, 4); $("[data-card-cvc]").textContent = cvc.value.replace(/./g, "•") || "•••"; });
    cvc.addEventListener("focus", function () { card.classList.add("flip"); });
    cvc.addEventListener("blur", function () { card.classList.remove("flip"); });
  }
  $$("[data-tabs]").forEach(function (group) {
    var btns = $$("[data-tab]", group);
    btns.forEach(function (b) {
      b.addEventListener("click", function () {
        btns.forEach(function (x) { x.classList.toggle("on", x === b); x.setAttribute("aria-selected", x === b); });
        $$("[data-panel]").forEach(function (p) {
          if (p.dataset.group === group.dataset.tabs) p.hidden = p.dataset.panel !== b.dataset.tab;
        });
      });
    });
    // без JS видны все панели; с JS — только первая
    var first = btns.filter(function (b) { return b.classList.contains("on"); })[0] || btns[0];
    if (first) first.click();
  });

  /* ---------- фото профиля: обрезка до квадрата и сжатие прямо в браузере ---------- */
  var avaForm = $("[data-ava-form]");
  if (avaForm) {
    var avaInput = $("[data-ava-input]", avaForm), avaPremium = avaForm.dataset.premium === "1";
    var avaBusy = function (on) { $$(".ava-cam, [data-ava-pick]").forEach(function (b) { b.classList.toggle("loading", on); }); };
    var avaUpload = function (blob, name) {
      var fd = new FormData();
      fd.append("avatar", blob, name);
      avaBusy(true);
      fetch(avaForm.action, {
        method: "POST", body: fd, credentials: "same-origin",
        headers: { "X-CSRFToken": token, "Accept": "application/json", "X-Requested-With": "fetch" }
      }).then(function (r) { return r.json(); }).then(function (j) {
        if (j.ok) { location.reload(); return; }
        avaBusy(false);
        toast(j.message || t("Не удалось загрузить фото."), "error");
      }).catch(function () { avaBusy(false); toast(t("Не удалось загрузить фото."), "error"); });
    };
    var avaSquare = function (file) {
      return new Promise(function (resolve, reject) {
        var img = new Image(), url = URL.createObjectURL(file);
        img.onload = function () {
          var S = 320, side = Math.min(img.naturalWidth, img.naturalHeight), c = document.createElement("canvas");
          c.width = c.height = S;
          var cx = c.getContext("2d");
          cx.imageSmoothingQuality = "high";
          cx.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, S, S);
          URL.revokeObjectURL(url);
          c.toBlob(function (b) { if (b) resolve(b); else reject(); }, "image/jpeg", 0.86);
        };
        img.onerror = function () { URL.revokeObjectURL(url); reject(); };
        img.src = url;
      });
    };
    $$("[data-ava-pick]").forEach(function (b) { b.addEventListener("click", function () { avaInput.click(); }); });
    avaInput.addEventListener("change", function () {
      var file = avaInput.files && avaInput.files[0];
      avaInput.value = "";
      if (!file) return;
      if (file.type === "image/gif" && avaPremium) {  // Premium: GIF как есть, чтобы анимация сохранилась
        if (file.size > 400 * 1024) { toast(t("GIF слишком большой: до 400 КБ."), "error"); return; }
        avaUpload(file, "avatar.gif");
        return;
      }
      avaSquare(file).then(function (b) { avaUpload(b, "avatar.jpg"); })
        .catch(function () { toast(t("Не получилось прочитать картинку. Попробуй JPG или PNG."), "error"); });
    });
  }

  /* ---------- обратный отсчёт до занятия ---------- */
  function untilText(iso) {
    var ms = new Date(iso.replace(" ", "T")) - new Date();
    if (ms <= 0) return t("уже началось");
    var m = Math.floor(ms / 60000), h = Math.floor(m / 60), d = Math.floor(h / 24);
    if (d >= 1) return t("через {d} д {h} ч", { d: d, h: h % 24 });
    if (h >= 1) return t("через {h} ч {m} мин", { h: h, m: m % 60 });
    return t("через {m} мин", { m: m });
  }
  var cds = $$("[data-countdown]");
  function tickCd() { cds.forEach(function (el) { el.textContent = untilText(el.dataset.countdown); }); }
  if (cds.length) { tickCd(); setInterval(tickCd, 30000); }

  /* ---------- копирование ссылки на профиль ---------- */
  $$("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var url = new URL(b.dataset.copy, location.href).href;
      (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(function () {
        toast(t("Ссылка скопирована"), "success");
      }).catch(function () { prompt("", url); });
    });
  });

  /* ---------- живой поиск друзей ---------- */
  var search = $("[data-live-search]");
  if (search) {
    var out = $("#search-results"), timer = 0, last = search.value;
    search.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(function () {
        var q = search.value.trim();
        if (q === last) return;
        last = q;
        history.replaceState(null, "", q ? "?q=" + encodeURIComponent(q) : location.pathname);
        if (q.replace(/^@/, "").length < 2) { out.innerHTML = ""; out.hidden = true; return; }
        fetch("/friends/search?q=" + encodeURIComponent(q), { credentials: "same-origin" })
          .then(function (r) { return r.text(); })
          .then(function (html) { if (search.value.trim() === q) { out.innerHTML = html; out.hidden = false; } });
      }, 220);
    });
  }

  /* ---------- счётчики в шапке (сообщения, заявки) ---------- */
  function setBadge(kind, n) {
    $$('[data-badge="' + kind + '"]').forEach(function (b) {
      var prev = +b.textContent || 0;
      b.textContent = n;
      b.hidden = !n;
      if (n > prev) { b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop"); }
    });
  }
  var lastUnread = null;
  function pulse() {
    if (document.hidden) return;
    api("/api/pulse").then(function (j) {
      if (j._status !== 200) return;
      setBadge("messages", j.messages || 0);
      setBadge("social", j.social || 0);
      if (lastUnread !== null && j.messages > lastUnread && !$("#chat")) toast(t("Новое сообщение"), "info");
      lastUnread = j.messages || 0;
    }).catch(function () {});
  }
  if (document.body.dataset.auth) { setInterval(pulse, 45000); document.addEventListener("visibilitychange", pulse); }

  /* ---------- мессенджер ---------- */
  var chat = $("#chat");
  if (chat) {
    var handle = chat.dataset.handle, body = $(".chat-body", chat), lastId = 0, lastDate = "", seen = +chat.dataset.seen || 0;
    var meGold = chat.dataset.gold === "1", otherGold = chat.dataset.otherGold === "1";
    var form = $("[data-chat]"), input = form && $("textarea", form);
    var EMOJI_ONLY = /^(?:\p{Extended_Pictographic}|\p{Emoji_Modifier}|‍|️|\s){1,12}$/u;
    var today = new Date(), yest = new Date(Date.now() - 864e5);
    function iso(d) { return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0"); }
    function dayLabel(ds) {
      if (ds === iso(today)) return t("Сегодня");
      if (ds === iso(yest)) return t("Вчера");
      return ds.slice(8, 10) + "." + ds.slice(5, 7) + "." + ds.slice(0, 4);
    }
    function decorate(el, m) {
      if (EMOJI_ONLY.test(m.body.trim()) && /\p{Extended_Pictographic}/u.test(m.body)) el.classList.add("big");
      if (m.mine && meGold) el.classList.add("gold");
      if (!m.mine && otherGold) el.classList.add("their-gold");
    }
    function markSeen() {
      $$(".msg.mine", body).forEach(function (el) {
        var s = $(".seen", el);
        if (s) s.textContent = +el.dataset.id <= seen ? "✓✓" : "✓";
      });
    }
    function addMsg(m) {
      if ($('.msg[data-id="' + m.id + '"]', body)) return;
      if (m.date !== lastDate) {
        var sep = document.createElement("div");
        sep.className = "msg-day";
        sep.textContent = dayLabel(m.date);
        body.appendChild(sep);
        lastDate = m.date;
      }
      var el = document.createElement("div");
      el.className = "msg" + (m.mine ? " mine" : "");
      el.dataset.id = m.id;
      var txt = document.createElement("span");
      txt.textContent = m.body;
      var meta = document.createElement("span");
      meta.className = "m-meta";
      meta.textContent = m.time;
      if (m.mine) { var s = document.createElement("span"); s.className = "seen"; s.textContent = m.id <= seen ? "✓✓" : "✓"; meta.appendChild(s); }
      el.appendChild(txt); el.appendChild(meta);
      decorate(el, m);
      body.appendChild(el);
      lastId = Math.max(lastId, m.id);
    }
    var initial = [];
    try { initial = JSON.parse(($("#chat-data") || {}).textContent || "[]"); } catch (e) {}
    initial.forEach(addMsg);
    var empty = $(".chat-hello", body);
    function scrollDown(smooth) { body.scrollTo({ top: body.scrollHeight, behavior: smooth ? "smooth" : "auto" }); }
    scrollDown(false);
    var polling = 0;
    function poll() {
      clearTimeout(polling);
      api("/api/chat/" + encodeURIComponent(handle) + "?after=" + lastId).then(function (j) {
        if (j.messages && j.messages.length) {
          if (empty) { empty.remove(); empty = null; }
          var near = body.scrollHeight - body.scrollTop - body.clientHeight < 140;
          j.messages.forEach(addMsg);
          if (near) scrollDown(true);
        }
        if (j.seen != null && j.seen !== seen) { seen = j.seen; markSeen(); }
      }).catch(function () {}).then(function () {
        polling = setTimeout(poll, document.hidden ? 20000 : 3500);
      });
    }
    polling = setTimeout(poll, 3500);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });

    function send(text) {
      text = (text || "").trim();
      if (!text) return;
      var btn = $("button[type=submit]", form);
      btn.disabled = true;
      api("/api/chat/" + encodeURIComponent(handle), {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ body: text })
      }).then(function (j) {
        btn.disabled = false;
        if (!j.ok) { toast(j.error || t("Не удалось отправить. Проверь связь."), "error"); return; }
        if (empty) { empty.remove(); empty = null; }
        addMsg(j.message);
        scrollDown(true);
        if (input.value.trim() === text) input.value = "";
        input.style.height = "";
        input.focus();
      }).catch(function () { btn.disabled = false; toast(t("Не удалось отправить. Проверь связь."), "error"); });
    }
    if (form) {
      form.addEventListener("submit", function (e) { e.preventDefault(); send(input.value); });
      input.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(input.value); }
      });
      input.addEventListener("input", function () { input.style.height = ""; input.style.height = Math.min(140, input.scrollHeight) + "px"; });
      $$("[data-sticker]").forEach(function (b) { b.addEventListener("click", function () { send(b.dataset.sticker); }); });
      if (finePointer) input.focus();
    }
  }
})();
