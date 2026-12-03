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
    this.version = 0;
    this.upcoming = [];
    this.setIds(ids);
  }

  setIds(ids) {
    this.ids = [...new Set(ids)];
    this.positions = new Map(this.ids.map((id, position) => [id, position]));
    this.bag = [];
    this.version++;
    this.upcoming = [];
    this.planKey = this.key();
  }

  key() { return `${this.version}:${this.shuffle}:${this.repeat}`; }

  checkPlan() {
    if (this.planKey !== this.key()) this.upcoming = [];
    this.planKey = this.key();
  }

  peek(count = 1) {
    this.checkPlan();
    const future = Object.assign(Object.create(Object.getPrototypeOf(this)), this, {
      played: new Set(this.played), history: [...this.history], bag: [...this.bag], upcoming: [...this.upcoming],
    });
    const ids = [];
    for (let index = 0; index < Math.min(5, Math.max(0, count)); index++) {
      const target = future.target(1, true);
      if (!target) break;
      ids.push(target.id);
      future.commit(target);
    }
    this.upcoming = ids;
    return [...ids];
  }

  canNext() {
    if (this.historyPosition < this.history.length - 1) return true;
    if (this.shuffle) return this.ids.some((id) => !this.played.has(id)) || (this.repeat === "all" && this.ids.length > 0);
    return (this.positions.get(this.current) ?? -1) < this.ids.length - 1 || (this.repeat === "all" && this.ids.length > 0);
  }

  target(direction, automatic = false) {
    this.checkPlan();
    if (direction < 0 || (!automatic && this.repeat === "one")) this.upcoming = [];
    if (automatic && this.repeat === "one") return {id: this.current, historyPosition: this.historyPosition};
    const historyPosition = this.historyPosition + direction;
    if (historyPosition >= 0 && historyPosition < this.history.length) {
      return {id: this.history[historyPosition], historyPosition};
    }
    if (this.shuffle) {
      if (direction < 0) return null;
      const planned = this.upcoming[0];
      if (this.positions.has(planned) && !this.played.has(planned)) return {id: planned};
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
      if (restart && this.positions.has(planned) && (this.ids.length === 1 || planned !== this.current)) return {id: planned};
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
    this.checkPlan();
    if (target.id === this.upcoming[0] && (target.historyPosition === undefined || target.historyPosition >= this.historyPosition)) this.upcoming.shift();
    else this.upcoming = [];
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
    this.version++;
    this.planKey = this.key();
  }
};
