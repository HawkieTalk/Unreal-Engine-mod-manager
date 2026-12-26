from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mod_manager.artwork import ARTWORK_SUFFIX, read_artwork
from mod_manager.mod_artwork import mod_image_identity, remove_mod_image
from mod_manager.install_conflicts import plan_install_conflicts
from mod_manager.models import ModItem
from mod_manager.mods import (
    append_mod_image,
    apply_mods_batch_result,
    discover_mods,
    import_mod_image,
    is_mod_file,
    mod_image_path,
    mod_image_paths,
    mods_view,
    parse_extensions,
    parse_group_extensions,
    replace_mod_cover,
)
from tests.cli_support import CliEnvironment


class ParseExtensionsTests(unittest.TestCase):
    def test_empty_extensions_show_everything_including_folders(self):
        self.assertEqual(parse_extensions({"mod_extensions": ""}), (True, [], True))

    def test_multiple_extensions_are_normalized(self):
        self.assertEqual(
            parse_extensions({"mod_extensions": ".pak, utoc, .UCAS"}),
            (False, [".pak", ".utoc", ".ucas"], False),
        )

    def test_folders_token_enables_folder_mods_alongside_extensions(self):
        self.assertEqual(
            parse_extensions({"mod_extensions": ".pak,.utoc,folders"}),
            (False, [".pak", ".utoc"], True),
        )

    def test_folders_only_excludes_all_files(self):
        self.assertEqual(parse_extensions({"mod_extensions": "folders"}), (False, [], True))

    def test_grouped_extensions_are_normalized_in_their_configured_order(self):
        self.assertEqual(
            parse_group_extensions({"mod_group_extensions": ".PAK, utoc ,.ucas,.pak"}),
            [".pak", ".utoc", ".ucas"],
        )

    def test_grouped_extensions_always_count_as_mod_files(self):
        cfg = {"mod_extensions": ".pak", "mod_group_extensions": ".utoc,.ucas"}
        self.assertEqual(parse_extensions(cfg), (False, [".pak", ".utoc", ".ucas"], False))


class DiscoverModsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "source"
        self.dst = Path(self.tmp.name) / "game"
        self.src.mkdir()
        self.dst.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _cfg(self, **overrides) -> dict:
        cfg = {
            "mods_source_dir": str(self.src),
            "game_mods_dir": str(self.dst),
            "mod_extensions": "",
            "mod_group_extensions": "",
            "mod_recursive_scan": False,
            "link_prefix": "",
            "install_mode": "link",
        }
        cfg.update(overrides)
        return cfg

    def test_default_config_includes_top_level_files_and_folders(self):
        (self.src / "weapon.pak").touch()
        (self.src / "FolderMod").mkdir()
        (self.src / "images").mkdir()

        items = discover_mods(self._cfg())

        names = {item.name for item in items}
        self.assertEqual(names, {"weapon.pak", "FolderMod"})
        folder_item = next(item for item in items if item.name == "FolderMod")
        self.assertTrue(folder_item.is_dir)

    def test_extensions_without_folders_token_excludes_directories(self):
        (self.src / "weapon.pak").touch()
        (self.src / "readme.txt").touch()
        (self.src / "FolderMod").mkdir()

        items = discover_mods(self._cfg(mod_extensions=".pak,.utoc"))

        self.assertEqual({item.name for item in items}, {"weapon.pak"})

    def test_folders_token_combined_with_extensions(self):
        (self.src / "weapon.pak").touch()
        (self.src / "readme.txt").touch()
        (self.src / "FolderMod").mkdir()

        items = discover_mods(self._cfg(mod_extensions=".pak,folders"))

        self.assertEqual({item.name for item in items}, {"weapon.pak", "FolderMod"})

    def test_recursive_scan_finds_nested_files_when_folders_excluded(self):
        nested = self.src / "Category" / "Sub"
        nested.mkdir(parents=True)
        (nested / "weapon.pak").touch()
        (self.src / "top.pak").touch()

        non_recursive = discover_mods(self._cfg(mod_extensions=".pak", mod_recursive_scan=False))
        self.assertEqual({item.name for item in non_recursive}, {"top.pak"})

        recursive = discover_mods(self._cfg(mod_extensions=".pak", mod_recursive_scan=True))
        self.assertEqual({item.name for item in recursive}, {"top.pak", "weapon.pak"})

    def test_recursive_scan_does_not_recurse_into_folder_mods(self):
        folder_mod = self.src / "FolderMod"
        folder_mod.mkdir()
        (folder_mod / "inner.pak").touch()

        items = discover_mods(self._cfg(mod_extensions=".pak,folders", mod_recursive_scan=True))

        self.assertEqual({item.name for item in items}, {"FolderMod"})

    def test_same_image_imported_for_different_mods_is_stored_per_mod_name(self):
        drop = Path(self.tmp.name) / "drop"
        drop.mkdir()
        image = drop / "preview.png"
        image.write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
            b"\x00\x00\x00\x03\x00\x01\x9a`\x1d\x15\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        cfg = self._cfg()

        ok_first, first_name = import_mod_image(cfg, "weapon.pak", image)
        ok_second, second_name = import_mod_image(cfg, "FolderMod", image)

        self.assertTrue(ok_first)
        self.assertTrue(ok_second)
        self.assertTrue(first_name.startswith("weapon.pak"))
        self.assertTrue(second_name.startswith("FolderMod"))
        first_path = mod_image_path(cfg, "weapon.pak")
        second_path = mod_image_path(cfg, "FolderMod")
        self.assertIsNotNone(first_path)
        self.assertIsNotNone(second_path)
        self.assertNotEqual(first_path, second_path)
        self.assertEqual(first_path.suffix, ARTWORK_SUFFIX)
        self.assertEqual(read_artwork(first_path), image.read_bytes())
        self.assertEqual(read_artwork(second_path), image.read_bytes())
        self.assertNotIn("preview", {p.name for p in (self.src / "images").iterdir()})

    def test_private_preview_replaces_display_of_legacy_copy_and_survives_a_failed_write(self):
        cfg = self._cfg()
        name = "weapon.pak"
        legacy = self.src / "images" / f"{name}.png"
        legacy.parent.mkdir()
        legacy.write_bytes(b"legacy preview")
        self.assertEqual(mod_image_path(cfg, name), legacy)
        ok, message = import_mod_image(cfg, name, b"new preview")
        self.assertTrue(ok, message)
        private = mod_image_path(cfg, name)
        self.assertEqual(private, legacy.with_suffix(ARTWORK_SUFFIX))
        with patch("mod_manager.artwork.os.replace", side_effect=PermissionError("locked")):
            ok, message = import_mod_image(cfg, name, b"replacement preview")
        self.assertFalse(ok)
        self.assertIn("locked", message)
        self.assertEqual(read_artwork(private), b"new preview")
        self.assertEqual(legacy.read_bytes(), b"legacy preview")
        self.assertEqual(set(legacy.parent.iterdir()), {legacy, private})

    def test_gallery_appends_after_legacy_cover_and_replaces_only_the_cover(self):
        cfg = self._cfg()
        name = "weapon.pak"
        legacy = self.src / "images" / f"{name}.png"
        legacy.parent.mkdir()
        legacy.write_bytes(b"legacy artwork")
        for data in (b"second image", b"third image"):
            ok, message = append_mod_image(cfg, name, data)
            self.assertTrue(ok, message)

        cover, *gallery = mod_image_paths(cfg, name)
        self.assertEqual(cover, legacy)
        self.assertEqual([read_artwork(path) for path in gallery], [b"second image", b"third image"])
        self.assertEqual(mod_image_paths(cfg, f"{name}.preview"), ())

        ok, message = replace_mod_cover(cfg, name, b"new cover")
        self.assertTrue(ok, message)
        cover, *unchanged_gallery = mod_image_paths(cfg, name)
        self.assertEqual(read_artwork(cover), b"new cover")
        self.assertEqual(legacy.read_bytes(), b"legacy artwork")
        self.assertEqual(unchanged_gallery, gallery)

    def test_gallery_cover_replacement_keeps_order_and_append_failure_keeps_contents(self):
        cfg = self._cfg()
        name = "FolderMod"
        folder = self.src / name
        folder.mkdir()
        internal = folder / "icon.png"
        internal.write_bytes(b"internal icon")
        cfg["mod_icon_path"] = internal.name
        self.assertEqual(mod_image_paths(cfg, name), (internal,))
        for data in (b"first image", b"second image"):
            ok, message = append_mod_image(cfg, name, data)
            self.assertTrue(ok, message)
        original = mod_image_paths(cfg, name)
        self.assertEqual(len(original), 2)
        self.assertEqual(mod_image_path(cfg, name), original[0])

        ok, message = replace_mod_cover(cfg, name, b"new first image")
        self.assertTrue(ok, message)
        with patch("mod_manager.mod_artwork.write_temporary_artwork", side_effect=PermissionError("locked")):
            ok, message = append_mod_image(cfg, name, b"failed image")
        self.assertFalse(ok)
        self.assertIn("locked", message)
        self.assertEqual(mod_image_paths(cfg, name), original)
        self.assertEqual([read_artwork(path) for path in original], [b"new first image", b"second image"])
        self.assertEqual(internal.read_bytes(), b"internal icon")

    def test_removing_external_artwork_reveals_the_next_gallery_image(self):
        cfg = self._cfg()
        name = "weapon.pak"
        first = self.src / "images" / f"{name}{ARTWORK_SUFFIX}"
        first.parent.mkdir()
        second = first.parent / ".gallery" / name / f"1{ARTWORK_SUFFIX}"
        second.parent.mkdir(parents=True)
        first.write_bytes(b"cover")
        second.write_bytes(b"slide")
        identity = mod_image_identity(cfg, name, first)

        self.assertIsNotNone(identity)
        self.assertEqual(remove_mod_image(cfg, name, first, identity), (True, first.name))
        self.assertEqual(mod_image_paths(cfg, name), (second,))

    def test_removing_internal_icon_or_replaced_artwork_is_rejected(self):
        cfg = self._cfg(mod_icon_path="icon.png")
        name = "FolderMod"
        folder = self.src / name
        folder.mkdir()
        icon = folder / "icon.png"
        icon.write_bytes(b"internal icon")
        identity = mod_image_identity(cfg, name, icon)
        self.assertIsNone(identity)
        removed, _message = remove_mod_image(cfg, name, icon, identity)
        self.assertFalse(removed)
        self.assertEqual(icon.read_bytes(), b"internal icon")

        cover = self.src / "images" / f"{name}{ARTWORK_SUFFIX}"
        cover.parent.mkdir()
        cover.write_bytes(b"old")
        captured = mod_image_identity(cfg, name, cover)
        self.assertIsNotNone(captured)
        cover.write_bytes(b"replacement")

        removed, message = remove_mod_image(cfg, name, cover, captured)

        self.assertFalse(removed)
        self.assertTrue(cover.exists())
        self.assertEqual(cover.read_bytes(), b"replacement")

    def test_artwork_remove_failure_preserves_the_file(self):
        cfg = self._cfg()
        cover = self.src / "images" / "weapon.pak.mmimg"
        cover.parent.mkdir()
        cover.write_bytes(b"preview")
        identity = mod_image_identity(cfg, "weapon.pak", cover)

        with patch("mod_manager.mod_artwork.Path.unlink", side_effect=PermissionError("locked")):
            removed, message = remove_mod_image(cfg, "weapon.pak", cover, identity)

        self.assertFalse(removed)
        self.assertIn("locked", message)
        self.assertEqual(cover.read_bytes(), b"preview")

    def test_artwork_remove_rejects_a_linked_images_root(self):
        cfg = self._cfg()
        cover = self.src / "images" / "weapon.pak.mmimg"
        cover.parent.mkdir()
        cover.write_bytes(b"preview")

        with patch("mod_manager.mod_artwork.is_junction", return_value=True):
            identity = mod_image_identity(cfg, "weapon.pak", cover)
            removed, _message = remove_mod_image(cfg, "weapon.pak", cover, identity)

        self.assertIsNone(identity)
        self.assertFalse(removed)
        self.assertEqual(cover.read_bytes(), b"preview")

    def test_gallery_rejects_a_name_outside_the_mod_source(self):
        cfg = self._cfg()
        ok, _message = append_mod_image(cfg, "../another-mod", b"preview")
        self.assertFalse(ok)
        self.assertFalse((self.src / "images").exists())

    def test_gallery_rejects_writes_without_a_configured_mod_source(self):
        ok, _message = append_mod_image({}, "weapon.pak", b"preview")
        self.assertFalse(ok)

    def test_is_mod_file_respects_folder_inclusion(self):
        folder = self.src / "FolderMod"
        folder.mkdir()
        pak = self.src / "weapon.pak"
        pak.touch()

        cfg_no_folders = self._cfg(mod_extensions=".pak")
        self.assertFalse(is_mod_file(folder, cfg_no_folders))
        self.assertTrue(is_mod_file(pak, cfg_no_folders))

        cfg_with_folders = self._cfg(mod_extensions=".pak,folders")
        self.assertTrue(is_mod_file(folder, cfg_with_folders))


class GroupedModTests(CliEnvironment, unittest.TestCase):
    GROUP = ".pak,.utoc,.ucas"

    def setUp(self) -> None:
        super().setUp()
        self.src = self.source
        self.dst = self.game

    def _cfg(self, **overrides) -> dict:
        cfg = {
            "mods_source_dir": str(self.src),
            "game_mods_dir": str(self.dst),
            "mod_extensions": ".pak,.utoc,.ucas",
            "mod_group_extensions": self.GROUP,
            "mod_recursive_scan": False,
            "link_prefix": "",
            "install_mode": "link",
        }
        cfg.update(overrides)
        return cfg

    def _touch_group(self, folder: Path, stem: str, suffixes=(".pak", ".utoc", ".ucas")) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        for suffix in suffixes:
            (folder / f"{stem}{suffix}").touch()

    def test_matching_files_become_one_mod_named_after_the_first_grouped_extension(self):
        self._touch_group(self.src, "Weapon")

        items = discover_mods(self._cfg())

        self.assertEqual([item.name for item in items], ["Weapon.pak"])
        self.assertEqual(
            sorted(f.src.name for f in items[0].install_files),
            ["Weapon.pak", "Weapon.ucas", "Weapon.utoc"],
        )

    def test_the_primary_member_follows_the_configured_extension_order(self):
        self._touch_group(self.src, "Weapon")

        items = discover_mods(self._cfg(mod_group_extensions=".ucas,.utoc,.pak"))

        self.assertEqual([item.name for item in items], ["Weapon.ucas"])
        self.assertEqual(items[0].src, self.src / "Weapon.ucas")

    def test_a_group_counts_as_installed_only_when_every_member_is_owned(self):
        self._touch_group(self.src, "Weapon")
        self._touch_group(self.dst, "Weapon")
        cfg = self._cfg(install_mode="copy")
        (mod,) = discover_mods(cfg)
        self.assertFalse(mod.has_installation)
        conflicts = plan_install_conflicts([mod])
        self.assertEqual(len(conflicts), 3)

        result = apply_mods_batch_result([mod], decisions={conflict: "replace" for conflict in conflicts})
        self.assertTrue(result.items[0].success)
        self.assertTrue(discover_mods(cfg)[0].installed)

        (self.dst / "Weapon.ucas").unlink()
        self.assertTrue(discover_mods(cfg)[0].partially_installed)

    def test_files_outside_the_grouped_list_stay_separate_mods(self):
        self._touch_group(self.src, "Weapon")
        (self.src / "Weapon.txt").touch()

        items = discover_mods(self._cfg(mod_extensions=".pak,.utoc,.ucas,.txt"))

        self.assertEqual(sorted(item.name for item in items), ["Weapon.pak", "Weapon.txt"])

    def test_grouping_never_merges_the_same_name_from_different_subfolders(self):
        self._touch_group(self.src / "First", "Weapon")
        self._touch_group(self.src / "Second", "Weapon")

        items = discover_mods(self._cfg(mod_recursive_scan=True))

        self.assertEqual([item.name for item in items], ["Weapon.pak", "Weapon.pak"])
        self.assertEqual(
            sorted(str(item.src.parent.name) for item in items),
            ["First", "Second"],
        )

    def test_a_lone_grouped_file_is_still_a_normal_mod(self):
        (self.src / "Solo.pak").touch()

        items = discover_mods(self._cfg())

        self.assertEqual([item.name for item in items], ["Solo.pak"])
        self.assertEqual(items[0].files, ())

    def test_the_link_prefix_still_applies_to_every_member(self):
        self._touch_group(self.src, "Weapon")

        items = discover_mods(self._cfg(link_prefix="_P"))

        self.assertEqual(
            sorted(f.dest.name for f in items[0].install_files),
            ["Weapon_P.pak", "Weapon_P.ucas", "Weapon_P.utoc"],
        )

    def test_the_install_mode_of_the_profile_reaches_every_mod(self):
        (self.src / "Solo.pak").touch()

        self.assertFalse(discover_mods(self._cfg())[0].copy_install)
        self.assertTrue(discover_mods(self._cfg(install_mode="copy"))[0].copy_install)


class ModsViewFavoriteTests(unittest.TestCase):
    def test_search_label_and_favorite_filters_are_combined(self):
        root = Path(tempfile.gettempdir())
        items = [
            ModItem("combat-favorite.pak", root / "a", root / "da", False, False),
            ModItem("combat-normal.pak", root / "b", root / "db", False, False),
            ModItem("ui-favorite.pak", root / "c", root / "dc", False, False),
        ]
        cfg = {"page_size": 10, "active_game_profile_id": "game", "link_prefix": ""}
        labels = {
            "combat-favorite.pak": "combat",
            "combat-normal.pak": "combat",
            "ui-favorite.pak": "ui",
        }

        with patch("mod_manager.mods.discover_mods", return_value=items), patch(
            "mod_manager.mods.ensure_mod_records"
        ), patch("mod_manager.mods.load_labels", return_value=labels), patch(
            "mod_manager.mods.load_mod_records", return_value={}
        ), patch("mod_manager.mods.load_favorites", return_value={"combat-favorite.pak", "ui-favorite.pak"}):
            with patch("mod_manager.mods.load_label_definitions", return_value={}):
                filtered, shown, page, pages, returned_labels = mods_view(
                    cfg, 1, "combat", "pak", "name", True
                )

        self.assertEqual([mod.name for mod in filtered], ["combat-favorite.pak"])
        self.assertEqual(shown, filtered)
        self.assertEqual((page, pages), (1, 1))
        self.assertEqual(returned_labels, labels)


if __name__ == "__main__":
    unittest.main()
