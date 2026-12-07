'use strict';

(() => {
  const NON_TEXT_INPUT_TYPES = new Set([
    'button',
    'checkbox',
    'color',
    'date',
    'datetime-local',
    'file',
    'hidden',
    'image',
    'month',
    'radio',
    'range',
    'reset',
    'submit',
    'time',
    'week',
  ]);

  const PUNCT_MAP = {
    ' ': { code: 'Space', vk: 32, shifted: false },
    '`': { code: 'Backquote', vk: 192, shifted: false },
    '~': { code: 'Backquote', vk: 192, shifted: true },
    '!': { code: 'Digit1', vk: 49, shifted: true },
    '@': { code: 'Digit2', vk: 50, shifted: true },
    '#': { code: 'Digit3', vk: 51, shifted: true },
    '$': { code: 'Digit4', vk: 52, shifted: true },
    '%': { code: 'Digit5', vk: 53, shifted: true },
    '^': { code: 'Digit6', vk: 54, shifted: true },
    '&': { code: 'Digit7', vk: 55, shifted: true },
    '*': { code: 'Digit8', vk: 56, shifted: true },
    '(': { code: 'Digit9', vk: 57, shifted: true },
    ')': { code: 'Digit0', vk: 48, shifted: true },
    '-': { code: 'Minus', vk: 189, shifted: false },
    '_': { code: 'Minus', vk: 189, shifted: true },
    '=': { code: 'Equal', vk: 187, shifted: false },
    '+': { code: 'Equal', vk: 187, shifted: true },
    '[': { code: 'BracketLeft', vk: 219, shifted: false },
    '{': { code: 'BracketLeft', vk: 219, shifted: true },
    ']': { code: 'BracketRight', vk: 221, shifted: false },
    '}': { code: 'BracketRight', vk: 221, shifted: true },
    '\\': { code: 'Backslash', vk: 220, shifted: false },
    '|': { code: 'Backslash', vk: 220, shifted: true },
    ';': { code: 'Semicolon', vk: 186, shifted: false },
    ':': { code: 'Semicolon', vk: 186, shifted: true },
    "'": { code: 'Quote', vk: 222, shifted: false },
    '"': { code: 'Quote', vk: 222, shifted: true },
    ',': { code: 'Comma', vk: 188, shifted: false },
    '<': { code: 'Comma', vk: 188, shifted: true },
    '.': { code: 'Period', vk: 190, shifted: false },
    '>': { code: 'Period', vk: 190, shifted: true },
    '/': { code: 'Slash', vk: 191, shifted: false },
    '?': { code: 'Slash', vk: 191, shifted: true },
  };

  let lastTarget = null;
  let lastTargetAt = 0;
  let lastRange = null;
  let lastCaret = null;

  function isTextControl(el) {
    if (!el || typeof el.tagName !== 'string') return false;
    const tag = el.tagName.toUpperCase();
    if (tag === 'TEXTAREA') return !el.disabled && !el.readOnly;
    if (tag === 'INPUT') {
      const type = String(el.type || 'text').toLowerCase();
      return !NON_TEXT_INPUT_TYPES.has(type) && !el.disabled && !el.readOnly;
    }
    return false;
  }

  function isContentEditable(el) {
    if (!el || el.nodeType !== 1) return false;
    if (el.isContentEditable === true) return true;
    const attr = typeof el.getAttribute === 'function' ? el.getAttribute('contenteditable') : null;
    return attr === '' || attr === 'true' || attr === 'plaintext-only';
  }

  function findEditableHost(node) {
    let current = node;
    while (current) {
      if (current.nodeType === 1) {
        if (isTextControl(current)) return current;
        if (isContentEditable(current)) {
          let host = current;
          while (host.parentElement && isContentEditable(host.parentElement)) {
            host = host.parentElement;
          }
          return host;
        }
      }
      current = current.parentNode;
    }
    return null;
  }

  function deepActiveElement(root) {
    let active = root?.activeElement ?? null;
    while (active && active.shadowRoot && active.shadowRoot.activeElement) {
      active = active.shadowRoot.activeElement;
    }
    return active;
  }

  function getSelectionRangeInside(host) {
    const selection = typeof window.getSelection === 'function' ? window.getSelection() : null;
    if (!selection || selection.rangeCount === 0) return null;
    const range = selection.getRangeAt(0);
    if (!range) return null;
    if (
      (range.startContainer === host || host.contains(range.startContainer)) &&
      (range.endContainer === host || host.contains(range.endContainer))
    ) {
      return range.cloneRange();
    }
    return null;
  }

  function recordTarget(candidate) {
    const host = findEditableHost(candidate);
    if (!host || !host.isConnected) return;
    lastTarget = host;
    lastTargetAt = Date.now();
    if (isTextControl(host)) {
      lastRange = null;
      if (typeof host.selectionStart === 'number' && typeof host.selectionEnd === 'number') {
        lastCaret = { start: host.selectionStart, end: host.selectionEnd };
      } else {
        const len = String(host.value || '').length;
        lastCaret = { start: len, end: len };
      }
    } else {
      lastCaret = null;
      const range = getSelectionRangeInside(host);
      if (range) lastRange = range;
    }
  }

  function resolveTarget() {
    const active = findEditableHost(deepActiveElement(document));
    if (active && active.isConnected) {
      recordTarget(active);
      return active;
    }
    if (lastTarget && lastTarget.isConnected && (isTextControl(lastTarget) || isContentEditable(lastTarget))) {
      return lastTarget;
    }
    return null;
  }

  function describeTarget(el) {
    if (!el) return '';
    const raw =
      (typeof el.getAttribute === 'function' &&
        (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name'))) ||
      '';
    const trimmed = String(raw).trim();
    const label = trimmed.length > 36 ? `${trimmed.slice(0, 35)}…` : trimmed;
    if (label) return label;
    if (isTextControl(el)) return el.tagName.toLowerCase();
    return 'editor';
  }

  function keyDescriptor(key) {
    if (key === 'Key.backspace') {
      return { key: 'Backspace', code: 'Backspace', vk: 8, shiftKey: false };
    }
    if (key === 'Key.left') {
      return { key: 'ArrowLeft', code: 'ArrowLeft', vk: 37, shiftKey: false };
    }
    if (key === 'Key.right') {
      return { key: 'ArrowRight', code: 'ArrowRight', vk: 39, shiftKey: false };
    }
    if (key === '\t') {
      return { key: 'Tab', code: 'Tab', vk: 9, shiftKey: false };
    }
    if (key === '\n') {
      return { key: 'Enter', code: 'Enter', vk: 13, shiftKey: true };
    }
    if (key.length === 1 && key >= 'a' && key <= 'z') {
      const upper = key.toUpperCase();
      return { key, code: `Key${upper}`, vk: upper.charCodeAt(0), shiftKey: false };
    }
    if (key.length === 1 && key >= 'A' && key <= 'Z') {
      return { key, code: `Key${key}`, vk: key.charCodeAt(0), shiftKey: true };
    }
    if (key.length === 1 && key >= '0' && key <= '9') {
      return { key, code: `Digit${key}`, vk: key.charCodeAt(0), shiftKey: false };
    }
    if (Object.prototype.hasOwnProperty.call(PUNCT_MAP, key)) {
      const info = PUNCT_MAP[key];
      return { key, code: info.code, vk: info.vk, shiftKey: info.shifted };
    }
    return { key, code: '', vk: 0, shiftKey: false };
  }

  function dispatchKeyboardEvent(target, type, info) {
    const KeyboardEventCtor = window.KeyboardEvent || globalThis.KeyboardEvent;
    const event = new KeyboardEventCtor(type, {
      key: info.key,
      code: info.code,
      keyCode: info.vk,
      which: info.vk,
      shiftKey: info.shiftKey,
      bubbles: true,
      cancelable: true,
      composed: true,
    });
    return target.dispatchEvent(event);
  }

  function dispatchInputEvent(target, type, inputType, data, cancelable) {
    const EventCtor = window.InputEvent || globalThis.InputEvent || window.Event || globalThis.Event;
    const event = new EventCtor(type, {
      inputType,
      data,
      bubbles: true,
      cancelable,
      composed: true,
    });
    return target.dispatchEvent(event);
  }

  function setNativeValue(el, value) {
    const tag = el.tagName.toUpperCase();
    const proto =
      tag === 'TEXTAREA'
        ? (window.HTMLTextAreaElement || globalThis.HTMLTextAreaElement)?.prototype
        : (window.HTMLInputElement || globalThis.HTMLInputElement)?.prototype;
    const descriptor = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
    if (descriptor && typeof descriptor.set === 'function') {
      descriptor.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function setCaretOnControl(el, caret, start, end = start) {
    const valueLen = String(el.value || '').length;
    const clampedStart = Math.max(0, Math.min(valueLen, start));
    const clampedEnd = Math.max(clampedStart, Math.min(valueLen, end));
    caret.start = clampedStart;
    caret.end = clampedEnd;
    if (typeof el.setSelectionRange === 'function') {
      try {
        el.setSelectionRange(clampedStart, clampedEnd);
      } catch {
        // Some input types (e.g. email/number) reject setSelectionRange; keep tracked caret.
      }
    }
  }

  function readCaretFromControl(el, caret) {
    const valueLen = String(el.value || '').length;
    if (
      document.activeElement === el &&
      typeof el.selectionStart === 'number' &&
      typeof el.selectionEnd === 'number'
    ) {
      caret.start = Math.max(0, Math.min(valueLen, el.selectionStart));
      caret.end = Math.max(caret.start, Math.min(valueLen, el.selectionEnd));
    } else {
      caret.start = Math.max(0, Math.min(valueLen, caret.start));
      caret.end = Math.max(caret.start, Math.min(valueLen, caret.end));
    }
    return caret;
  }

  function prevCodePointStart(str, index) {
    if (index <= 0) return 0;
    const prev = index - 1;
    const code = str.charCodeAt(prev);
    if (code >= 0xdc00 && code <= 0xdfff && prev > 0) {
      const high = str.charCodeAt(prev - 1);
      if (high >= 0xd800 && high <= 0xdbff) return prev - 1;
    }
    return prev;
  }

  function nextCodePointEnd(str, index) {
    if (index >= str.length) return str.length;
    const code = str.charCodeAt(index);
    if (code >= 0xd800 && code <= 0xdbff && index + 1 < str.length) {
      const low = str.charCodeAt(index + 1);
      if (low >= 0xdc00 && low <= 0xdfff) return index + 2;
    }
    return index + 1;
  }

  function collectLeafUnits(root) {
    const units = [];
    const walk = (node) => {
      if (!node) return;
      if (node.nodeType === 3) {
        units.push({ type: 'text', node });
        return;
      }
      if (node.nodeType === 1 && node.tagName && node.tagName.toUpperCase() === 'BR') {
        units.push({ type: 'br', node });
        return;
      }
      const children = node.childNodes || [];
      for (let i = 0; i < children.length; i += 1) {
        walk(children[i]);
      }
    };
    walk(root);
    return units;
  }

  function childIndexOf(node) {
    const parent = node.parentNode;
    if (!parent) return 0;
    const children = parent.childNodes || [];
    for (let i = 0; i < children.length; i += 1) {
      if (children[i] === node) return i;
    }
    return 0;
  }

  function createCollapsedRangeAtEnd(root) {
    const range = document.createRange();
    const units = collectLeafUnits(root);
    if (units.length > 0) {
      const last = units[units.length - 1];
      if (last.type === 'text') {
        range.setStart(last.node, last.node.data.length);
        range.collapse(true);
        return range;
      }
      range.setStart(last.node.parentNode, childIndexOf(last.node) + 1);
      range.collapse(true);
      return range;
    }
    range.setStart(root, (root.childNodes || []).length);
    range.collapse(true);
    return range;
  }

  function rangeToLinearOffset(root, container, offset) {
    let total = 0;
    let found = false;

    const walk = (node) => {
      if (found || !node) return;
      if (node === container) {
        if (node.nodeType === 3) {
          total += Math.min(offset, node.data.length);
          found = true;
          return;
        }
        const children = node.childNodes || [];
        const limit = Math.min(offset, children.length);
        for (let i = 0; i < limit; i += 1) {
          countSubtree(children[i]);
        }
        found = true;
        return;
      }
      if (node.nodeType === 3) {
        total += node.data.length;
        return;
      }
      if (node.nodeType === 1 && node.tagName && node.tagName.toUpperCase() === 'BR') {
        total += 1;
        return;
      }
      const children = node.childNodes || [];
      for (let i = 0; i < children.length; i += 1) {
        walk(children[i]);
        if (found) return;
      }
    };

    const countSubtree = (node) => {
      if (!node) return;
      if (node.nodeType === 3) {
        total += node.data.length;
        return;
      }
      if (node.nodeType === 1 && node.tagName && node.tagName.toUpperCase() === 'BR') {
        total += 1;
        return;
      }
      const children = node.childNodes || [];
      for (let i = 0; i < children.length; i += 1) {
        countSubtree(children[i]);
      }
    };

    walk(root);
    return total;
  }

  function setRangeFromLinearOffset(root, range, targetOffset) {
    const units = collectLeafUnits(root);
    let remaining = Math.max(0, targetOffset);

    for (let i = 0; i < units.length; i += 1) {
      const unit = units[i];
      if (unit.type === 'text') {
        const len = unit.node.data.length;
        if (remaining <= len) {
          range.setStart(unit.node, remaining);
          range.collapse(true);
          return;
        }
        remaining -= len;
      } else {
        if (remaining === 0) {
          range.setStart(unit.node.parentNode, childIndexOf(unit.node));
          range.collapse(true);
          return;
        }
        remaining -= 1;
        if (remaining === 0) {
          range.setStart(unit.node.parentNode, childIndexOf(unit.node) + 1);
          range.collapse(true);
          return;
        }
      }
    }

    const endRange = createCollapsedRangeAtEnd(root);
    range.setStart(endRange.startContainer, endRange.startOffset);
    range.collapse(true);
  }

  function linearLength(root) {
    let total = 0;
    for (const unit of collectLeafUnits(root)) {
      total += unit.type === 'text' ? unit.node.data.length : 1;
    }
    return total;
  }

  function syncDomSelection(root, range) {
    const selection = typeof window.getSelection === 'function' ? window.getSelection() : null;
    if (selection && (document.activeElement === root || (typeof document.hasFocus === 'function' && document.hasFocus()))) {
      try {
        selection.removeAllRanges();
        selection.addRange(range.cloneRange());
      } catch {
        // Ignore selection sync failures in background frames.
      }
    }
    const EventCtor = window.Event || globalThis.Event;
    document.dispatchEvent(new EventCtor('selectionchange'));
  }

  function ensureRangeInside(root, range) {
    if (
      range &&
      range.startContainer &&
      (range.startContainer === root || root.contains(range.startContainer))
    ) {
      return range;
    }
    return createCollapsedRangeAtEnd(root);
  }

  function insertTextInContentEditable(root, range, text) {
    let active = ensureRangeInside(root, range);
    if (!active.collapsed) {
      active.deleteContents();
    }
    if (active.startContainer.nodeType === 3) {
      const node = active.startContainer;
      const offset = active.startOffset;
      node.insertData(offset, text);
      active.setStart(node, offset + text.length);
      active.collapse(true);
      return active;
    }
    const textNode = document.createTextNode(text);
    active.insertNode(textNode);
    active.setStart(textNode, text.length);
    active.collapse(true);
    return active;
  }

  function insertLineBreakInContentEditable(root, range) {
    let active = ensureRangeInside(root, range);
    if (!active.collapsed) {
      active.deleteContents();
    }
    if (active.startContainer.nodeType === 3) {
      const node = active.startContainer;
      const offset = active.startOffset;
      const parent = node.parentNode;
      if (offset === 0) {
        const br = document.createElement('br');
        parent.insertBefore(br, node);
        active.setStart(node, 0);
        active.collapse(true);
        return active;
      }
      if (offset < node.data.length) {
        const tail = node.splitText(offset);
        const br = document.createElement('br');
        parent.insertBefore(br, tail);
        active.setStart(tail, 0);
        active.collapse(true);
        return active;
      }
      const br = document.createElement('br');
      parent.insertBefore(br, node.nextSibling);
      active.setStart(parent, childIndexOf(br) + 1);
      active.collapse(true);
      return active;
    }
    const br = document.createElement('br');
    active.insertNode(br);
    active.setStart(br.parentNode, childIndexOf(br) + 1);
    active.collapse(true);
    return active;
  }

  function deleteBackwardInContentEditable(root, range) {
    const active = ensureRangeInside(root, range);
    if (!active.collapsed) {
      active.deleteContents();
      active.collapse(true);
      return active;
    }
    const currentOffset = rangeToLinearOffset(root, active.startContainer, active.startOffset);
    if (currentOffset <= 0) return active;

    // Walk units to locate the character or <br> right before currentOffset.
    const units = collectLeafUnits(root);
    let pos = 0;
    for (let i = 0; i < units.length; i += 1) {
      const unit = units[i];
      if (unit.type === 'text') {
        const len = unit.node.data.length;
        if (currentOffset <= pos + len) {
          const localEnd = currentOffset - pos;
          const localStart = prevCodePointStart(unit.node.data, localEnd);
          unit.node.deleteData(localStart, localEnd - localStart);
          active.setStart(unit.node, localStart);
          active.collapse(true);
          return active;
        }
        pos += len;
      } else {
        if (currentOffset === pos + 1) {
          const parent = unit.node.parentNode;
          const idx = childIndexOf(unit.node);
          parent.removeChild(unit.node);
          active.setStart(parent, idx);
          active.collapse(true);
          setRangeFromLinearOffset(root, active, currentOffset - 1);
          return active;
        }
        pos += 1;
      }
    }
    return active;
  }

  function moveCaretInContentEditable(root, range, delta) {
    const active = ensureRangeInside(root, range);
    if (!active.collapsed) {
      active.collapse(delta < 0);
      return active;
    }
    const total = linearLength(root);
    const current = rangeToLinearOffset(root, active.startContainer, active.startOffset);
    const next = Math.max(0, Math.min(total, current + delta));
    setRangeFromLinearOffset(root, active, next);
    return active;
  }

  function applyTransition(session, key, pressed) {
    const target = session.target;
    const info = keyDescriptor(key);

    if (!pressed) {
      dispatchKeyboardEvent(target, 'keyup', info);
      return;
    }

    const keyDownAllowed = dispatchKeyboardEvent(target, 'keydown', info);
    if (!keyDownAllowed) return;

    if (isTextControl(target)) {
      const caret = readCaretFromControl(target, session.caret);
      const value = String(target.value || '');

      if (key === 'Key.left') {
        const nextPos =
          caret.start !== caret.end ? caret.start : prevCodePointStart(value, caret.start);
        setCaretOnControl(target, caret, nextPos);
        return;
      }
      if (key === 'Key.right') {
        const nextPos =
          caret.start !== caret.end ? caret.end : nextCodePointEnd(value, caret.end);
        setCaretOnControl(target, caret, nextPos);
        return;
      }
      if (key === 'Key.backspace') {
        const allowed = dispatchInputEvent(target, 'beforeinput', 'deleteContentBackward', null, true);
        if (!allowed) return;
        let delStart = caret.start;
        let delEnd = caret.end;
        if (delStart === delEnd) {
          if (delStart === 0) return;
          delStart = prevCodePointStart(value, delStart);
        }
        const nextValue = value.slice(0, delStart) + value.slice(delEnd);
        setNativeValue(target, nextValue);
        setCaretOnControl(target, caret, delStart);
        session.mutated = true;
        dispatchInputEvent(target, 'input', 'deleteContentBackward', null, false);
        return;
      }
      if (key === '\n') {
        if (target.tagName.toUpperCase() !== 'TEXTAREA') return;
        const allowed = dispatchInputEvent(target, 'beforeinput', 'insertLineBreak', null, true);
        if (!allowed) return;
        const nextValue = value.slice(0, caret.start) + '\n' + value.slice(caret.end);
        setNativeValue(target, nextValue);
        setCaretOnControl(target, caret, caret.start + 1);
        session.mutated = true;
        dispatchInputEvent(target, 'input', 'insertLineBreak', null, false);
        return;
      }

      const allowed = dispatchInputEvent(target, 'beforeinput', 'insertText', key, true);
      if (!allowed) return;
      const nextValue = value.slice(0, caret.start) + key + value.slice(caret.end);
      setNativeValue(target, nextValue);
      setCaretOnControl(target, caret, caret.start + key.length);
      session.mutated = true;
      dispatchInputEvent(target, 'input', 'insertText', key, false);
      return;
    }

    // contenteditable target
    if (key === 'Key.left') {
      session.range = moveCaretInContentEditable(target, session.range, -1);
      syncDomSelection(target, session.range);
      return;
    }
    if (key === 'Key.right') {
      session.range = moveCaretInContentEditable(target, session.range, 1);
      syncDomSelection(target, session.range);
      return;
    }
    if (key === 'Key.backspace') {
      const allowed = dispatchInputEvent(target, 'beforeinput', 'deleteContentBackward', null, true);
      if (!allowed) {
        const refreshed = getSelectionRangeInside(target);
        if (refreshed) session.range = refreshed;
        return;
      }
      session.range = deleteBackwardInContentEditable(target, session.range);
      syncDomSelection(target, session.range);
      session.mutated = true;
      dispatchInputEvent(target, 'input', 'deleteContentBackward', null, false);
      return;
    }
    if (key === '\n') {
      const allowed = dispatchInputEvent(target, 'beforeinput', 'insertLineBreak', null, true);
      if (!allowed) {
        const refreshed = getSelectionRangeInside(target);
        if (refreshed) session.range = refreshed;
        return;
      }
      session.range = insertLineBreakInContentEditable(target, session.range);
      syncDomSelection(target, session.range);
      session.mutated = true;
      dispatchInputEvent(target, 'input', 'insertLineBreak', null, false);
      return;
    }

    const allowed = dispatchInputEvent(target, 'beforeinput', 'insertText', key, true);
    if (!allowed) {
      const refreshed = getSelectionRangeInside(target);
      if (refreshed) session.range = refreshed;
      return;
    }
    session.range = insertTextInContentEditable(target, session.range, key);
    syncDomSelection(target, session.range);
    session.mutated = true;
    dispatchInputEvent(target, 'input', 'insertText', key, false);
  }

  document.addEventListener('focusin', (event) => recordTarget(event.target), true);
  document.addEventListener('pointerdown', (event) => recordTarget(event.target), true);
  document.addEventListener('keyup', (event) => recordTarget(event.target), true);
  document.addEventListener(
    'selectionchange',
    () => {
      if (typeof document.hasFocus === 'function' && !document.hasFocus()) return;
      const active = findEditableHost(deepActiveElement(document));
      if (active) recordTarget(active);
    },
    true,
  );

  browser.runtime.onMessage.addListener((message) => {
    if (!message || typeof message !== 'object') return;
    if (message.type !== 'query-target') return;

    const target = resolveTarget();
    const active = findEditableHost(deepActiveElement(document));
    const focused = Boolean(target && active && target === active);
    const updatedAt = target ? (focused ? Date.now() : lastTargetAt) : 0;

    browser.runtime
      .sendMessage({
        type: 'frame-target',
        hasTarget: Boolean(target),
        focused,
        label: target ? describeTarget(target) : '',
        updatedAt,
      })
      .catch(() => {});

    return Promise.resolve({ ok: true });
  });

  browser.runtime.onConnect.addListener((port) => {
    if (port.name !== 'hex-typing') return;

    let session = null;

    function finishSession() {
      if (!session) return;
      const done = session;
      session = null;
      if (done.mutated && isTextControl(done.target) && done.target.isConnected) {
        const EventCtor = window.Event || globalThis.Event;
        done.target.dispatchEvent(new EventCtor('change', { bubbles: true }));
      }
    }

    port.onMessage.addListener((message) => {
      if (!message || typeof message !== 'object') return;

      if (message.type === 'begin') {
        const target = resolveTarget();
        if (!target) {
          port.postMessage({
            type: 'error',
            error: 'Click inside a text box on the page first.',
          });
          port.disconnect();
          return;
        }
        if (isTextControl(target)) {
          const len = String(target.value || '').length;
          const start =
            typeof target.selectionStart === 'number'
              ? target.selectionStart
              : lastCaret
                ? Math.min(len, lastCaret.start)
                : len;
          const end =
            typeof target.selectionEnd === 'number'
              ? target.selectionEnd
              : lastCaret
                ? Math.min(len, lastCaret.end)
                : start;
          session = { target, caret: { start, end }, range: null, mutated: false };
        } else {
          const range =
            getSelectionRangeInside(target) ||
            ensureRangeInside(target, lastRange);
          session = { target, caret: null, range, mutated: false };
        }
        port.postMessage({ type: 'ready', label: describeTarget(target) });
        return;
      }

      if (message.type === 'key') {
        if (!session || !session.target || !session.target.isConnected) {
          port.postMessage({
            type: 'error',
            error: 'Target editor was removed from the page.',
          });
          session = null;
          port.disconnect();
          return;
        }
        try {
          applyTransition(session, message.key, Boolean(message.pressed));
        } catch (err) {
          port.postMessage({
            type: 'error',
            error: err?.message || String(err),
          });
          session = null;
          port.disconnect();
        }
        return;
      }

      if (message.type === 'end') {
        finishSession();
      }
    });

    port.onDisconnect.addListener(() => {
      finishSession();
    });
  });
})();
