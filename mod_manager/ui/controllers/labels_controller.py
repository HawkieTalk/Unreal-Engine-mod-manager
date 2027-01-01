from __future__ import annotations

from copy import deepcopy

from PySide6 import QtCore

from ...i18n import t
from ...labels import AUTOMATIC, MANUAL, LabelDefinition, LabelState, merge_label_states
from ...storage import load_label_state, save_label_state
from ..dialogs import prompts
from ..pages.labels import LabelsPage
from ..theme import tokens
from ..widgets.label_fragments import FragmentDraft
from .label_artwork_controller import LabelArtworkController
from .widget_registry import ACTIONS


class LabelsController(QtCore.QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.page = LabelsPage()
        self.editor = self.page.editor
        self.artwork = LabelArtworkController(self)
        self.drafts: dict[str, LabelState] = {}
        self.saved: dict[str, LabelState] = {}
        self.renames: dict[str, dict[str, str]] = {}
        self.fragments: dict[str, dict[str, FragmentDraft]] = {}
        self.name_inputs: dict[str, dict[str, str]] = {}
        self.profile_id = ""
        self.selected = ""
        self._loading = False
        self._rebuilding = False
        self._save_failed = False
        self._saving = False
        self.save_timer = QtCore.QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(tokens.LABEL_SAVE_DELAY_MS)
        self.save_timer.timeout.connect(self.save)
        editor = self.editor
        editor.labelSelected.connect(self._select)
        editor.nameEdited.connect(self._rename)
        editor.ruleEdited.connect(self._edit)
        editor.membershipChanged.connect(self._check)
        editor.addRequested.connect(self.add)
        editor.deleteRequested.connect(self.delete)
        editor.retryRequested.connect(self.save)
        editor.reloadRequested.connect(self.reload_saved)
        window.registry.extend(ACTIONS, editor.toolbar.buttons.values())

    @property
    def state(self) -> LabelState:
        return self.drafts[self.profile_id]

    def activate(self) -> bool:
        self.save_timer.stop()
        self.profile_id = str(self.window.cfg.get("active_game_profile_id") or "")
        try:
            current = load_label_state()
        except (OSError, ValueError) as error:
            prompts.show_error(self.window, t('labels'), str(error))
            return False
        unfinished = any(draft.unfinished for draft in self.fragments.get(self.profile_id, {}).values())
        unfinished = unfinished or bool(self.name_inputs.get(self.profile_id))
        if self.profile_id not in self.drafts or (self.drafts[self.profile_id] == self.saved.get(self.profile_id) and not unfinished):
            self.drafts[self.profile_id] = deepcopy(current)
            self.saved[self.profile_id] = deepcopy(current)
            self.renames[self.profile_id] = {name: name for name in current.definitions}
            self.fragments[self.profile_id] = {}
            self.name_inputs[self.profile_id] = {}
        self._rebuild(self.selected)
        return True

    def _rebuild(self, selected: str = "") -> None:
        self._rebuilding = True
        self._loading = True
        definitions = self.state.definitions
        self.editor.set_labels(definitions, self._counts())
        self._loading = False
        if definitions:
            self.editor.select_label(selected)
        else:
            self.selected = ""
            self._loading = True
            self.editor.clear_label()
            self._loading = False
        self.editor.toolbar.set_enabled("delete", bool(definitions))
        self._rebuilding = False
        self._update_status()

    def _counts(self) -> dict[str, int]:
        return self.state.counts(self.window.current_mod_names)

    def _refresh_items(self) -> None:
        if self.selected not in self.state.definitions:
            self._rebuild()
            return
        self.editor.refresh_labels(self.state.definitions, self._counts())

    def _select(self, selected: str) -> None:
        if self._loading:
            return
        if not self._rebuilding and self.selected and self.selected in self.state.definitions:
            self.save(commit_fragments=True)
        if selected not in self.state.definitions:
            self._rebuild()
            return
        self.selected = selected
        definition = self.state.definitions[self.selected]
        self._loading = True
        draft = self.fragments[self.profile_id].setdefault(
            self.selected, FragmentDraft(list(definition.terms), exclusions=list(definition.exclusions)))
        self.editor.bind_label(
            self.name_inputs[self.profile_id].get(self.selected, self.selected),
            definition,
            draft,
            self.window.current_mod_names,
            {mod for mod, labels in self.state.assignments.items() if self.selected in labels},
        )
        self._loading = False
        self._preview()

    def _rename(self, name: str) -> None:
        if self._loading or not self.selected:
            return
        self.save_timer.stop()
        self.name_inputs[self.profile_id][self.selected] = name
        try:
            old = self.selected
            self.state.rename(old, name)
        except ValueError as error:
            self.editor.set_status(str(error))
            self.window.workspace.set_dirty("labels", True)
            return
        self.selected = name.strip()
        self.name_inputs[self.profile_id].pop(old, None)
        draft = self.fragments[self.profile_id].pop(old, None)
        if draft is not None:
            self.fragments[self.profile_id][self.selected] = draft
        self.renames[self.profile_id] = {original: self.selected if value == old else value for original, value in self.renames[self.profile_id].items()}
        self.editor.rename_selected_label(self.selected)
        self._preview()

    def _edit(self) -> None:
        if self._loading or not self.selected:
            return
        definition = self.state.definitions[self.selected]
        definition.mode = AUTOMATIC if self.editor.mode_box.currentIndex() else MANUAL
        definition.terms = self.editor.terms_edit.draft.preview_terms()
        definition.exclusions = self.editor.terms_edit.draft.preview_exclusions()
        self.editor.set_automatic(definition.mode == AUTOMATIC)
        self._preview()

    def _check(self, mod: str, checked: bool) -> None:
        if mod in self.window.runner.pending_mods:
            members = {name for name in self.window.current_mod_names if self.selected in self.state.members(name)}
            self.editor.manual_model.set_choices(self.window.current_mod_names, members)
            return
        self.state.assign(self.selected, [mod], checked)
        self._preview()

    def _preview(self) -> None:
        names = [mod for mod in self.window.current_mod_names if self.selected in self.state.members(mod)]
        definition = self.state.definitions[self.selected]
        self.editor.show_matches(self.selected, definition, names)
        self._update_status()
        if not self._loading:
            self.save_timer.start()

    def _update_status(self) -> None:
        changed = self.state != self.saved[self.profile_id] or bool(self.name_inputs[self.profile_id])
        self.editor.set_status(t('unsaved_changes') if changed else t('all_saved'))
        dirty = any(state != self.saved.get(profile) or bool(self.name_inputs.get(profile))
                    for profile, state in self.drafts.items())
        dirty = dirty or bool(self.selected and self.editor.name_edit.text().strip() != self.selected)
        self.window.workspace.set_dirty("labels", dirty)

    def add(self) -> None:
        index = 1
        name = t('new_label')
        while any(value.casefold() == name.casefold() for value in self.state.definitions):
            index += 1
            name = t('new_label_value0', value0=f'{index}')
        self.state.definitions[name] = LabelDefinition()
        self._rebuild(name)
        self.editor.focus_name()
        self.save_timer.start()

    def delete(self) -> None:
        if self.selected:
            self.renames[self.profile_id] = {original: "" if value == self.selected else value for original, value in self.renames[self.profile_id].items()}
            self.state.delete(self.selected)
            self.fragments[self.profile_id].pop(self.selected, None)
            self.name_inputs[self.profile_id].pop(self.selected, None)
            self.selected = ""
            self._rebuild()
            self.editor.set_status(t('unsaved_changes'))
            self.save_timer.start()

    def _commit_fragments(self) -> bool:
        drafts = self.fragments[self.profile_id]
        try:
            values = {name: (draft.committed_terms(), draft.committed_exclusions())
                      for name, draft in drafts.items() if name in self.state.definitions}
            candidate = deepcopy(self.state)
            for name, (terms, exclusions) in values.items():
                candidate.definitions[name].terms = list(terms)
                candidate.definitions[name].exclusions = list(exclusions)
            candidate.validate()
        except ValueError as error:
            self.editor.set_status(str(error))
            return False
        for name, (terms, exclusions) in values.items():
            draft = drafts[name]
            changed = draft.unfinished
            draft.commit_inputs(terms, exclusions)
            if changed and name == self.selected:
                self.editor.terms_edit.bind(draft)
        self.drafts[self.profile_id] = candidate
        return True

    def save(self, *, reconcile: bool = True, commit_fragments: bool = False) -> None:
        self.save_timer.stop()
        if self.profile_id not in self.drafts or self.profile_id != str(self.window.cfg.get("active_game_profile_id") or ""):
            return
        if commit_fragments and not self._commit_fragments():
            return
        if self.window.busy or self.window.runner.barrier_pending:
            self.save_timer.start()
            return
        if self._saving:
            return
        was_failed = self._save_failed
        self._save_failed = False
        if self.name_inputs[self.profile_id]:
            self.editor.set_status(t('enter_a_unique_nonempty_label_name_before_saving'))
            return
        candidate = deepcopy(self.state)
        for name, draft in self.fragments[self.profile_id].items():
            try:
                candidate.definitions[name].terms = draft.committed_terms()
                candidate.definitions[name].exclusions = draft.committed_exclusions()
            except ValueError as error:
                self.editor.set_status(str(error))
                return
        try:
            candidate.validate()
        except ValueError as error:
            self.editor.set_status(str(error))
            return
        if candidate == self.saved[self.profile_id] and not was_failed and not reconcile:
            return
        profile_id = self.profile_id
        saved = deepcopy(self.saved[profile_id])
        renames = deepcopy(self.renames[profile_id])
        original = deepcopy((self.state, self.fragments[profile_id], self.name_inputs[profile_id]))
        self._saving = True

        def worker():
            try:
                latest = load_label_state()
                merged = merge_label_states(saved, candidate, latest, renames)
                if merged != latest:
                    save_label_state(merged)
                return latest, merged, None
            except (OSError, ValueError) as error:
                return None, None, str(error)

        def done(result):
            self._saving = False
            latest, merged, error = result
            if error is not None:
                self._save_failed = True
                self.editor.set_status(error)
                self.window._set_status(t("operation_failed", label=t("labels"), error=error))
                self.editor.show_recovery_actions(True)
                return
            current = (self.state, self.fragments[profile_id], self.name_inputs[profile_id])
            if current != original:
                self.saved[profile_id] = deepcopy(merged)
                self.save_timer.start()
                return
            self._complete_save(candidate, latest, merged, was_failed)

        self.window._run_action(t("labels"), worker, done)

    def _complete_save(self, candidate, latest, merged, was_failed) -> None:
        for name, draft in tuple(self.fragments[self.profile_id].items()):
            if name not in merged.definitions:
                del self.fragments[self.profile_id][name]
            elif (merged.definitions[name].terms != candidate.definitions[name].terms
                  or merged.definitions[name].exclusions != candidate.definitions[name].exclusions):
                draft.terms = list(merged.definitions[name].terms)
                draft.exclusions = list(merged.definitions[name].exclusions)
                draft.pending = draft.edited = ""
                draft.editing = None
                if name == self.selected:
                    self.editor.terms_edit.bind(draft)
        self.drafts[self.profile_id] = merged
        self.saved[self.profile_id] = deepcopy(merged)
        self.window.filters.reconcile_labels(self.state.definitions, self.renames[self.profile_id])
        self.renames[self.profile_id] = {name: name for name in self.state.definitions}
        self.editor.show_recovery_actions(False)
        self._refresh_items()
        if self.selected in merged.definitions:
            self.editor.refresh_definition(merged.definitions[self.selected])
        if merged != latest:
            self.window.refresh_mods(self.window._selected_mod_names())
        self._update_status()
        if was_failed:
            self.window._set_status(t("all_saved"))

    def reload_saved(self) -> None:
        if prompts.ask_yes_no(self.window, t("labels"), t("discard_label_draft"), default_no=True):
            self.reset()

    def remap_mods(self, renamed) -> None:
        for profile, old, new in renamed:
            for states in (self.drafts, self.saved):
                state = states.get(profile)
                if state is not None and old in state.assignments and old != new:
                    state.assignments[new] = state.assignments.pop(old)

    def flush(self) -> bool:
        self.save(commit_fragments=True)
        return not self._save_failed

    def shutdown(self) -> bool:
        self.save(reconcile=False, commit_fragments=True)
        saved = not self._save_failed
        self.save_timer.stop()
        return saved

    def reset(self) -> None:
        self.save_timer.stop()
        self._save_failed = False
        try:
            self.saved[self.profile_id] = load_label_state()
        except (OSError, ValueError) as error:
            prompts.show_error(self.window, t('labels'), str(error))
            return
        self.drafts[self.profile_id] = deepcopy(self.saved[self.profile_id])
        self.fragments[self.profile_id] = {}
        self.name_inputs[self.profile_id] = {}
        self.renames[self.profile_id] = {name: name for name in self.state.definitions}
        self._rebuild(self.selected)
        self.editor.set_status(t('all_saved'))
        self.editor.show_recovery_actions(False)
