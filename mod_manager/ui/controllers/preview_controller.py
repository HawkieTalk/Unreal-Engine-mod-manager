from __future__ import annotations

from ...i18n import t

from pathlib import Path

from ...dragdrop import read_clipboard_paths
from ...mod_artwork import mod_image_identity, remove_mod_image
from ...mods import IMAGE_EXTENSIONS, append_mod_image, replace_mod_cover
from ...workers import _run_import_batch
from ..image_clipboard import read_clipboard_image
from ..dialogs import prompts
from ..image_io import image_reader, read_image_payload, read_preview_image
from ..image_source import PreviewSource, clipboard_source


def prepare_preview_image(path: Path) -> bytes:
    with image_reader(path) as reader:
        image, payload = read_image_payload(reader, t("cannot_prepare_the_preview_image"))
    if image.isNull():
        raise ValueError(t("mod_image_unreadable", image=path.name))
    return payload


def run_library_import_batch(cfg: dict, tasks: list) -> tuple:
    return _run_import_batch(cfg, tasks, prepare_image=prepare_preview_image)


def _preview_file_filter() -> str:
    return t("images_value0", value0=" ".join(f"*{suffix}" for suffix in IMAGE_EXTENSIONS))


class PreviewController:
    def __init__(self, window):
        self.window = window

    def paste_paths(self, paths) -> None:
        release = getattr(paths, "close", None)
        sources = tuple(PreviewSource(Path(path), release if index == 0 else None) for index, path in enumerate(paths))
        if sources:
            self._apply(sources, add=True)

    def paste_image(self, path: Path) -> None:
        self._apply((PreviewSource(path, lambda: path.unlink(missing_ok=True)),), add=True)

    def _clipboard_source(self) -> PreviewSource | None:
        return clipboard_source(read_clipboard_paths, read_clipboard_image)

    def choose(self) -> None:
        names = self.window._selected_mod_names()
        if not names or not self.window._mods_available(names):
            return
        try:
            source = self._clipboard_source()
        except OSError as exc:
            prompts.show_error(self.window, t('text_1e63fa10de76'), t('cannot_assign_preview_value0', value0=str(exc)))
            return
        if source:
            choice = "cancel"
            try:
                if not read_preview_image(source.path).isNull():
                    choice = prompts.choose_preview_image(self.window, source.path, len(names), clipboard=True)
                else:
                    choice = "file"
            finally:
                if choice != "apply":
                    source.close()
            if choice == "apply":
                self._apply((source,), names, confirmed=True)
                return
            if choice != "file":
                return
        file_name = prompts.choose_open_file(self.window, t('set_mod_image'), _preview_file_filter())
        if file_name:
            self._apply((PreviewSource(Path(file_name)),), names)

    def choose_add(self) -> None:
        names = self.window._selected_mod_names()
        if not names or not self.window._mods_available(names):
            return
        files = prompts.choose_files(self.window, t("add_mod_images_title"), _preview_file_filter())
        if files:
            self._apply(tuple(PreviewSource(Path(file)) for file in files), names, add=True)

    def remove(self, mod_name: str, path: Path) -> None:
        if not self.window._mods_available([mod_name]):
            return
        cfg = dict(self.window.cfg)
        identity = mod_image_identity(cfg, mod_name, path)
        if identity is None:
            return
        if not prompts.ask_yes_no(
            self.window, t("remove_mod_image"), t("remove_mod_image_confirm", image=path.name), default_no=True,
        ):
            return
        if (not self.window._mods_available([mod_name])
                or any(cfg.get(key) != self.window.cfg.get(key)
                       for key in ("active_game_profile_id", "mods_source_dir", "game_mods_dir"))):
            return

        def worker():
            return remove_mod_image(cfg, mod_name, path, identity)

        def done(result):
            removed, message = result
            if not removed:
                prompts.show_error(self.window, t("remove_mod_image"), message)
                return
            self.window._invalidate_mod_image(mod_name)
            self.window._set_status(t("mod_image_removed", image=message))

        self.window._run_action(
            t("removing_mod_image"), worker, done, mod_names=(mod_name,), config=cfg,
        )

    def _apply(self, sources: tuple[PreviewSource, ...], names: list[str] | None = None, *,
               add: bool = False, confirmed: bool = False) -> None:
        submitted = False
        title = t("add_mod_images_title") if add else t("text_1e63fa10de76")

        def release_sources():
            for source in sources:
                source.close()

        try:
            if self.window.busy:
                return
            names = list(names if names is not None else self.window._selected_mod_names())
            if not names:
                name = self.window._choose_mod_for_image()
                if not name:
                    return
                names = [name]
            if not self.window._mods_available(names):
                return
            if len(names) > 1 and not confirmed:
                options = {"added": len(sources)} if add else {}
                if prompts.choose_preview_image(self.window, sources[0].path, len(names), **options) != "apply":
                    return
            cfg = dict(self.window.cfg)
            save = append_mod_image if add else replace_mod_cover

            def worker():
                applied, errors = set(), []
                try:
                    for source in sources:
                        try:
                            data = prepare_preview_image(source.path)
                        except (OSError, ValueError) as exc:
                            errors.append(str(exc))
                            continue
                        for name in names:
                            ok, message = save(cfg, name, data)
                            if ok:
                                applied.add(name)
                            else:
                                errors.append(f"{name}: {source.path.name}: {message}")
                    return [name for name in names if name in applied], errors
                finally:
                    release_sources()

            def done(result):
                applied, errors = result
                for name in applied:
                    self.window._invalidate_mod_image(name)
                self.window.refresh_mods(names)
                self.window._set_status(t('preview_images_updated_value0_failed_value1', value0=f'{len(applied)}', value1=f'{len(errors)}'))
                if errors:
                    report = prompts.show_error if not applied else prompts.show_warning
                    report(self.window, title, "\n".join(errors))

            label = t("add_mod_images_title") if add else t("setting_preview_images")
            self.window._run_action(label, worker, done, mod_names=names)
            submitted = True
        finally:
            if not submitted:
                release_sources()
