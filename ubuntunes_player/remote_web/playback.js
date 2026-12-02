"use strict";

// Queue identities stay independent of browsing, pagination and desktop playback.
globalThis.UbunTunesQueue = class {
  constructor(ids, current, {shuffle = false, repeat = "off", random = Math.random} = {}) {
    this.current = current;
    this.shuffle = shuffle;
    this.repeat = repeat;
    this.random = random;
    this.played = new Set([current]);
    this.history = [current];
    this.historyPosition = 0;
    this.setIds(ids);
  }

  setIds(ids) {
    this.ids = [...new Set(ids)];
    this.positions = new Map(this.ids.map((id, position) => [id, position]));
    this.bag = [];
  }

  canNext() {
    if (this.historyPosition < this.history.length - 1) return true;
    if (this.shuffle) return this.ids.some((id) => !this.played.has(id)) || (this.repeat === "all" && this.ids.length > 0);
    return (this.positions.get(this.current) ?? -1) < this.ids.length - 1 || (this.repeat === "all" && this.ids.length > 0);
  }

  target(direction, automatic = false) {
    if (automatic && this.repeat === "one") return {id: this.current, historyPosition: this.historyPosition};
    const historyPosition = this.historyPosition + direction;
    if (historyPosition >= 0 && historyPosition < this.history.length) {
      return {id: this.history[historyPosition], historyPosition};
    }
    if (this.shuffle) {
      if (direction < 0) return null;
      // A complete round excludes every song already played, even after toggles.
      while (this.bag.length) {
        const id = this.bag.pop();
        if (this.positions.has(id) && !this.played.has(id)) return {id};
      }
      let pending = this.ids.filter((id) => !this.played.has(id));
      let restart = false;
      if (!pending.length) {
        if (this.repeat !== "all" || !this.ids.length) return null;
        this.played.clear();
        pending = [...this.ids];
        restart = true;
      }
      for (let index = pending.length - 1; index > 0; index--) {
        const swap = Math.floor(this.random() * (index + 1));
        [pending[index], pending[swap]] = [pending[swap], pending[index]];
      }
      if (restart && pending.length > 1) {
        const previous = pending.indexOf(this.current);
        if (previous >= 0) pending.unshift(...pending.splice(previous, 1));
      }
      this.bag = pending;
      return {id: this.bag.pop()};
    }
    let position = (this.positions.get(this.current) ?? -1) + direction;
    if (position < 0 || position >= this.ids.length) {
      if (this.repeat !== "all" || !this.ids.length) return null;
      position = direction > 0 ? 0 : this.ids.length - 1;
      this.played.clear();
    }
    return {id: this.ids[position]};
  }

  commit(target) {
    this.current = target.id;
    this.played.add(target.id);
    if (target.historyPosition !== undefined) {
      this.historyPosition = target.historyPosition;
    } else {
      this.history.splice(this.historyPosition + 1);
      if (this.history[this.history.length - 1] !== target.id) this.history.push(target.id);
      if (this.history.length > 1000) this.history.splice(0, this.history.length - 1000);
      this.historyPosition = this.history.length - 1;
    }
  }
};
