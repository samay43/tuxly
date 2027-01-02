import {
  changeSettings,
  type Connection,
  fetchSettings,
  type Mode,
  type ModelChoice,
} from "./brain";

export function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export interface SettingsState {
  /** Null until it was read. The brain then uses the saved one. */
  mode: Mode | null;
  connection: ModelChoice | null;
  /** What went wrong when the settings were read or saved. */
  problem: string | null;
}

export const UNKNOWN: SettingsState = { mode: null, connection: null, problem: null };

/**
 * Keeps what the window shows in step with what the brain has saved. What the user just chose is
 * always newer than an answer that is still on its way.
 */
export class Settings {
  private state = UNKNOWN;
  private choices = 0;
  /** Why the mode couldn't be saved. It then counts until the brain is started again. */
  private unsaved: string | null = null;
  /** One request after the other, so that the last choice is also saved last. */
  private queue: Promise<void> = Promise.resolve();

  constructor(
    private readonly connection: Connection,
    private readonly onChange: (state: SettingsState) => void,
  ) {}

  /** Another window, the terminal, or the model at the user's wish can have changed them. */
  refresh(): Promise<void> {
    return this.enqueue(async () => {
      const choices = this.choices;
      try {
        const saved = await fetchSettings(this.connection);
        const newer = choices !== this.choices || this.unsaved !== null;
        this.update(newer ? { ...this.state, connection: saved.connection } : saved);
      } catch (error) {
        this.update({ ...this.state, problem: `The settings couldn’t be read. ${messageOf(error)}` });
      }
    });
  }

  choose(mode: Mode): Promise<void> {
    this.choices += 1;
    this.update({ ...this.state, mode });
    return this.enqueue(async () => {
      try {
        await changeSettings(this.connection, { mode });
        this.unsaved = null;
        this.update({ ...this.state, problem: null });
      } catch (error) {
        this.unsaved = `Your choice counts for now, but couldn’t be saved. ${messageOf(error)}`;
        this.update({ ...this.state, problem: this.unsaved });
      }
    });
  }

  /** Shows only what is saved, because the brain decides by that whether anything goes online. */
  chooseConnection(connection: ModelChoice): Promise<void> {
    return this.enqueue(async () => {
      try {
        const saved = await changeSettings(this.connection, { connection });
        this.update({ ...this.state, connection: saved.connection, problem: this.unsaved });
      } catch (error) {
        // Without an answer, nobody knows whether it was saved.
        const saved = await fetchSettings(this.connection).catch(() => this.state);
        const problem = `The connection couldn’t be changed. ${messageOf(error)}`;
        this.update({ ...this.state, connection: saved.connection, problem });
      }
    });
  }

  private enqueue(work: () => Promise<void>): Promise<void> {
    this.queue = this.queue.then(work);
    return this.queue;
  }

  private update(state: SettingsState) {
    this.state = state;
    this.onChange(state);
  }
}
