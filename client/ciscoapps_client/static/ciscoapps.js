/* What the pages do with a script, as CUCM's pages: every page works without it.

   - the menus with the keyboard: Enter or Space opens, the arrows move, Esc closes;
   - "Loading, please wait." while the next page is awaited;
   - a list: Select All, Clear All, the box of the heading, "Rows per Page" at once;
   - a page that follows a work in progress: its content is read again, the rest does not move.

   Written for Cisco Apps from what CUCM's pages do, not from their scripts. The Content-Security-Policy allows this file by
   its exact address; nothing is written inside the pages. */
(function () {
  "use strict";

  function each(list, work) {
    Array.prototype.forEach.call(list, work);
  }

  /* ----- the menus with the keyboard ----------------------------------------------------------- */

  function menus(bar) {
    var titles = bar.querySelectorAll(".navButton");
    bar.classList.add("keys");  // the style sheet no longer opens a menu for the Tab key

    function show(item) {  // the menu to open, or null: none
      each(bar.children, function (one) {
        one.classList.toggle("udmR", one === item);
        one.querySelector(".navButton").setAttribute("aria-expanded", one === item ? "true" : "false");
      });
    }

    function closeNow() {
      show(null);
      bar.classList.add("closed");  // one that the mouse opened goes away at once too
    }

    function step(list, from, by) {  // round at both ends
      list[(Array.prototype.indexOf.call(list, from) + by + list.length) % list.length].focus();
    }

    function onTitle(title, item, key) {
      var links = item.querySelector("ul").querySelectorAll("a");
      if (key === "Enter" || key === " ") {
        bar.classList.remove("closed");
        show(item);
      } else if (key === "ArrowRight") {
        step(titles, title, 1);
      } else if (key === "ArrowLeft") {
        step(titles, title, -1);
      } else if (key === "ArrowDown") {
        if (item.classList.contains("udmR") && links.length) {
          links[0].focus();
        }
      } else if (key === "Escape") {
        closeNow();
      } else {
        return false;
      }
      return true;
    }

    function onEntry(link, item, key) {
      var links = item.querySelector("ul").querySelectorAll("a");
      if (key === "ArrowDown") {
        step(links, link, 1);
      } else if (key === "ArrowUp" && link !== links[0]) {
        step(links, link, -1);
      } else if (key === "ArrowUp" || key === "ArrowLeft" || key === "Escape") {
        item.querySelector(".navButton").focus();
        closeNow();
      } else {
        return false;
      }
      return true;
    }

    bar.addEventListener("keydown", function (event) {
      var item = event.target.closest("#udm > li");
      if (!item || event.ctrlKey || event.altKey || event.metaKey) {
        return;
      }
      var title = event.target.closest(".navButton");
      if (title ? onTitle(title, item, event.key) : onEntry(event.target, item, event.key)) {
        event.preventDefault();
      }
    });
    bar.addEventListener("focusin", function (event) {
      var item = event.target.closest("#udm > li");
      if (item && !item.classList.contains("udmR")) {
        show(event.target.closest(".navButton") ? null : item);  // Tab closes every menu, and opens none
      }
    });
    bar.addEventListener("focusout", function (event) {
      if (!bar.contains(event.relatedTarget)) {
        show(null);
      }
    });
    function mouse() {  // the mouse leads again
      bar.classList.remove("closed");
      show(null);
    }

    bar.addEventListener("mouseover", mouse);
    bar.addEventListener("mousemove", function (event) {
      if (event.movementX || event.movementY) {  // browsers send this event for a mouse that rests, too
        mouse();
      }
    });
    document.addEventListener("mousedown", function (event) {
      if (!bar.contains(event.target)) {
        closeNow();
      }
    });
    window.addEventListener("resize", closeNow);
    show(null);
  }

  /* ----- "Loading, please wait." --------------------------------------------------------------- */

  var LATE = 200;  // ms: a page that comes at once does not flash (CUCM's box has no such delay)
  var LONGEST = 60000;  // ms: no page came, and nothing said so (Apache gives up after 30 s)
  var box = null;
  var timer = null;
  var aside = false;  // the click opens another tab or window: this page stays

  function ready() {
    clearTimeout(timer);
    if (box) {
      box.hidden = true;
    }
  }

  function loading() {
    clearTimeout(timer);
    timer = setTimeout(function () {
      if (!box) {
        box = document.createElement("div");
        box.id = "user-status-box";
        box.setAttribute("role", "status");
        document.body.appendChild(box);
      }
      box.hidden = false;
      box.textContent = "Loading, please wait.";
      timer = setTimeout(ready, LONGEST);
    }, LATE);
  }

  function leaves(element) {  // does it load a page here? A file, another window and a button for a script do not
    return !["target", "download", "data-file", "data-do"].some(function (name) {
      return element.hasAttribute(name);
    });
  }

  document.addEventListener("click", function (event) {
    aside = event.ctrlKey || event.shiftKey || event.metaKey;
  }, true);
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[href]");
    if (!link || event.defaultPrevented || event.button || event.ctrlKey || event.shiftKey || event.metaKey || event.altKey) {
      return;
    }
    var here = link.href.split("#")[0] === window.location.href.split("#")[0] && link.hash;
    if (!here && /^https?:$/.test(link.protocol) && leaves(link)) {
      loading();
    }
  });
  document.addEventListener("submit", function (event) {
    var button = event.submitter;
    var other = aside;
    aside = false;
    if (!other && !event.defaultPrevented && leaves(event.target) && (!button || leaves(button))) {
      loading();
    }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      ready();  // Esc stops the load
    }
  });
  window.addEventListener("pageshow", ready);  // back from the browser's memory
  window.addEventListener("pagehide", ready);
  if (window.navigation) {
    window.navigation.addEventListener("navigateerror", ready);  // the browser's Stop button
  }

  /* ----- a list -------------------------------------------------------------------------------- */

  /* One listener each for the whole page: a list that is read again (below) keeps them. */
  function rows() {
    var keys = false;  // the drop-down of "Rows per Page" is used with the keyboard

    function tick(on) {
      each(document.querySelectorAll('input[name="selected"], input[name="masterCheckBox"]'), function (one) {
        one.checked = on;
      });
    }

    function isControl(event) {
      return event.target.id === "rowsPerPageControl" && event.target.form;
    }

    document.documentElement.classList.add("scripts");  // the style sheet shows the box of the heading
    document.addEventListener("click", function (event) {
      var button = event.target.closest('[data-do="select-all"], [data-do="clear-all"]');
      if (button) {
        event.preventDefault();
        tick(button.dataset.do === "select-all");
      }
    });
    document.addEventListener("mousedown", function () {
      keys = false;
    });
    // At once with the mouse; with the keyboard, whose arrows change the value at each step, on Enter.
    document.addEventListener("keydown", function (event) {
      if (isControl(event)) {
        keys = true;
        if (event.key === "Enter") {
          event.preventDefault();
          event.target.form.requestSubmit();
        }
      }
    });
    document.addEventListener("change", function (event) {
      if (event.target.name === "masterCheckBox") {
        tick(event.target.checked);
      } else if (isControl(event) && !keys) {
        event.target.form.requestSubmit();
      }
    });
  }

  /* ----- a work in progress -------------------------------------------------------------------- */

  /* The page's content is read again from data-live, every data-every seconds: only the parts that are not as before are
     replaced, and what somebody was doing there stays: the cursor, a tick, a typed text, the place in a log. The answer
     without data-live is the end of the work: its title bar and its buttons are shown too, once. When there is no good
     answer (the session ended, the service restarts), the page is loaded, and whoever answers says it. */
  function follow(part) {
    var address = part.dataset.live;
    var RETRY = 2000;
    var MOST = 5;  // failures in a row
    var FIELDS = "input, select, textarea, button, a[href], [tabindex]";
    var failures = 0;
    var seen = texts(part);

    function texts(page) {
      return Array.prototype.map.call(page.children, function (one) {
        return one.outerHTML;
      });
    }

    function keep(old, fresh) {
      var before = old.querySelectorAll(FIELDS);
      var after = fresh.querySelectorAll(FIELDS);
      var logs = fresh.querySelectorAll(".log");
      var same = before.length === after.length;
      each(before, function (one, i) {
        var twin = one.id ? fresh.querySelector("#" + CSS.escape(one.id)) : null;
        if (one.type === "checkbox") {
          twin = Array.prototype.find.call(after, function (other) {
            return other.type === "checkbox" && other.name === one.name && other.value === one.value;
          });
          if (twin && one.checked !== one.defaultChecked) {
            twin.checked = one.checked;
          }
        } else if (twin && "defaultValue" in one && one.type !== "hidden" && one.value !== one.defaultValue) {
          twin.value = one.value;
        }
        if (one === document.activeElement) {
          focused = twin || (same ? after[i] : null);
        }
      });
      each(old.querySelectorAll(".log"), function (one, i) {
        if (logs[i] && one.scrollTop < 0) {  // the reader went up: the same lines stay in view
          moved.push([logs[i], one.scrollTop, one.scrollHeight]);
        }
      });
    }

    var focused = null;
    var moved = [];

    function update(next) {
      var now = texts(next);
      var fresh = Array.from(next.children);
      var old = Array.from(part.children);
      focused = null;
      moved = [];
      if (old.length === fresh.length) {
        old.forEach(function (one, i) {
          if (seen[i] !== now[i]) {
            keep(one, fresh[i]);
            one.replaceWith(fresh[i]);
          }
        });
      } else {
        keep(part, next);
        part.replaceChildren.apply(part, fresh);
      }
      seen = now;
      moved.forEach(function (log) {
        log[0].scrollTop = log[1] - (log[0].scrollHeight - log[2]);
      });
      if (focused) {
        focused.focus({ preventScroll: true });
      }
    }

    function last(page) {
      var top = document.getElementById("topnavbar");
      each(document.querySelectorAll("#mainbody > button, #topnavbar > .titlebar, #topnavbar > .toolbar"), function (one) {
        one.remove();
      });
      each(page.querySelectorAll("#topnavbar > .titlebar, #topnavbar > .toolbar"), function (one) {
        top.appendChild(one);
      });
      each(page.querySelectorAll("#mainbody > button"), function (one) {
        document.body.insertBefore(one, document.body.firstChild);
      });
      document.title = page.title;
      part.removeAttribute("data-live");
    }

    function again(wait) {
      setTimeout(ask, wait);
    }

    function ask() {
      if (document.visibilityState === "hidden") {
        again(Number(part.dataset.every) * 1000);
        return;
      }
      window.fetch(address, { credentials: "same-origin", cache: "no-store", redirect: "manual" }).then(function (response) {
        if (!response.ok) {  // a redirect too
          window.location.reload();
          return undefined;
        }
        return response.text().then(function (text) {
          var page = new DOMParser().parseFromString(text, "text/html");
          var next = page.getElementById(part.id);
          if (!next) {
            window.location.reload();
            return;
          }
          failures = 0;
          update(next);
          if (next.dataset.live) {
            again(Number(part.dataset.every) * 1000);
          } else {
            last(page);
          }
        });
      }).catch(function () {
        failures += 1;
        if (failures >= MOST) {
          window.location.reload();
        } else {
          again(RETRY);
        }
      });
    }

    again(Number(part.dataset.every) * 1000);
  }

  var bar = document.getElementById("udm");
  if (bar) {
    menus(bar);
  }
  rows();
  var live = document.querySelector("[data-live]");
  if (live && typeof window.fetch === "function") {
    follow(live);
  }
}());
