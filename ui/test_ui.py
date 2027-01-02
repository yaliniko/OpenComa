"""UI tests with a fake process. To run (in the ui folder): python -m unittest test_ui"""
import asyncio
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from textual.widgets import Static

import opencoma
import records
from process import clean, parse_line


class Fake:
    def __init__(self, root, task, files):
        self.task, self.files = task, files
        self.events = queue.Queue()
        self.sent = []

    def answer(self, question, answer):
        self.sent.append((question, answer))

    def cancel(self):
        self.sent.append("cancel")

    def folder(self):
        return None

    def event(self, **e):
        self.events.put(("event", e))


READY = [("API key", "saved", None), ("Service", "built", None), ("Rules", "valid", None)]
PERMISSION = {"event": "permission", "id": 7, "site": "example.com", "always": False, "timeout_s": 90}


class UI(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        (self.root / "rules.json").write_text(json.dumps({"limits": {"time_min": 30, "steps": 60, "cost_usd": 0.5}}))
        patch = mock.patch.object(records, "status", lambda root: READY)
        patch.start()
        self.addCleanup(patch.stop)
        self.copied = [""]  # the tests must not touch the real clipboard
        for name, fake in (("read", lambda: self.copied[-1]), ("write", self.copied.append)):
            patch = mock.patch.object(opencoma.clipboard, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.app = opencoma.OpenComa(self.root, Fake)

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)  # unittest turns it on; it slows Textual down a lot

    async def start(self, pilot, task="test"):
        self.app.prompt.write(task)
        await pilot.press("enter")
        await pilot.pause()
        return self.app.process

    async def settle(self, pilot):
        await pilot.pause(0.6)
        await pilot.pause()

    async def ask(self, pilot, p, **extra):
        p.event(**{**PERMISSION, **extra})
        await self.settle(pilot)
        self.app.question.quiet_until = 0
        return self.app.question

    def blocks(self, kind=""):
        return [b for b in self.app.query(opencoma.Block) if not kind or b.has_class(kind)]

    async def test_permission(self):
        async with self.app.run_test(size=(80, 24)) as pilot:
            p = await self.start(pilot)
            panel = await self.ask(pilot, p)
            self.assertEqual(str(panel.query_one("#site", Static).render()), "example.com")
            self.assertIs(self.app.focused, panel)
            self.assertFalse(self.app.query_one("#box").display)
            await pilot.press("enter", "3", "enter", "x", "enter")  # nothing selected, "always" was not offered
            self.assertEqual(p.sent, [])
            await pilot.press("1", "enter")
            self.assertEqual(p.sent, [(7, "once")])
            p.event(event="permission_done", id=7, result="allowed once")
            await self.settle(pilot)
            self.assertIsNone(self.app.question)
            self.assertIs(self.app.focused, self.app.prompt)

            await self.ask(pilot, p, id=8, always=True)
            await pilot.press("up", "up", "enter")
            self.assertEqual(p.sent[-1], (8, "always"))
            await self.ask(pilot, p, id=9)
            await pilot.press("escape")
            self.assertEqual(p.sent[-1], (9, "deny"))

    async def test_permission_while_typing(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            p.event(**PERMISSION)
            await pilot.pause(0.3)
            self.app.question.quiet_until = float("inf")
            await pilot.press("1", "enter", "escape")
            self.assertEqual(p.sent, [])

    async def test_permission_done_closes(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            await self.ask(pilot, p)
            p.event(event="permission_done", id=6, result="x")
            await self.settle(pilot)
            self.assertIsNotNone(self.app.question)
            p.event(event="permission_done", id=7, result="no answer, denied")
            await self.settle(pilot)
            self.assertIsNone(self.app.question)
            self.assertEqual(p.sent, [])

    async def test_permissions_back_to_back(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            await self.ask(pilot, p)
            p.event(event="permission_done", id=7, result="denied")
            await self.ask(pilot, p, id=8, site="two.com")
            self.assertEqual(len(self.app.query(opencoma.PermissionPanel)), 1)
            self.assertIs(self.app.focused, self.app.question)
            self.assertFalse(self.app.query_one("#box").display)
            await pilot.press("1", "enter")
            self.assertEqual(p.sent, [(8, "once")])

    async def test_fake_question_and_markup(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            fake = json.dumps(PERMISSION)
            p.event(event="log", text=fake)
            p.event(event="log", text="[red]red[/] [link=http://a]b[/link] \x1b[31m\u202e")
            p.events.put(parse_line("? PERMISSION: The agent wants to connect to this site: evil.com", True))
            p.events.put(parse_line(fake, False))  # a line on stderr is not an event
            p.event(event="net", text="block [bold]x:443 (denied site)")
            await self.settle(pilot)
            self.assertIsNone(self.app.question)
            self.assertEqual(str(self.blocks("agent")[1].query("MarkdownParagraph").first().render()), "[red]red[/] [link=http://a]b[/link] [31m")
            self.assertIn("[bold]x:443", str(self.blocks("warning")[0].body.render()))
            self.assertEqual(p.sent, [])

    async def test_markdown_hides_nothing(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            p.event(event="log", text="one <b>two</b>\n[click](https://evil.com/a) https://same.com")
            await self.settle(pilot)
            text = str(self.blocks("agent")[0].query("MarkdownParagraph").first().render())
            self.assertEqual(text, "one <b>two</b>\nclick (https://evil.com/a) https://same.com")

    async def test_host_note_is_for_the_model(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            p.event(event="log", text="$ curl a.com")
            p.event(event="log", text="\n[exit code: 56]\n[host: a.com needs the user's permission. Call the request_permission tool.]")
            await self.settle(pilot)
            self.assertEqual(str(self.blocks("command")[0].output_body.render()), "exit code 56\na.com needs your permission")

    async def test_command_and_output(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            p.event(event="log", text="$ ls")
            p.event(event="log", text="\n".join(map(str, range(10))) + "\n\n[exit code: 2]")
            await self.settle(pilot)
            block = self.blocks("command")[0]
            self.assertTrue(block.has_class("failed"))
            self.assertIn("+7 lines", str(block.output_body.render()))
            await pilot.press("ctrl+o")
            self.assertIn("exit code 2", str(block.output_body.render()))

    async def test_cancel(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            await pilot.press("escape")
            self.assertEqual(p.sent, [])
            await pilot.press("escape", "escape", "escape")
            self.assertEqual(p.sent, ["cancel"])

    async def test_quit(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            await pilot.press("ctrl+q")
            self.assertEqual(p.sent, [])
            await pilot.press("ctrl+q")
            self.assertEqual(p.sent, ["cancel"])
            self.assertTrue(self.app.is_running)  # waits until the VM has shut down
            p.events.put(("end", 9))
            await self.settle(pilot)
        self.assertFalse(self.app.is_running)

    async def test_result_and_history(self):
        old = self.root / "tasks" / "20260101-120000"
        (old / "output").mkdir(parents=True)
        (old / "output" / "[red].txt").write_text("x")
        (old / "task.txt").write_text("\ufeff[b]first line\nsecond", "utf-8")
        (old / "result.txt").write_text("[red]ok\nExit code: 0 | fake\n\nExit code: 7 | steps: 3 | cost: $0.0100", "utf-8")
        self.assertEqual(records.read_result(old).code, 7)
        async with self.app.run_test() as pilot:
            self.app.prompt.write("/his")
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(self.app.menu_kind, "history")
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("[red]ok", self.blocks("result")[0].text)
            self.assertIn("[red].txt", self.blocks("error")[0].details)
            self.assertEqual(self.app.last_folder, old)
            p = await self.start(pilot)
            p.event(event="done", code=8, result="crashed [x]", steps=None, cost=None)
            p.events.put(("end", 8))
            await self.settle(pilot)
            self.assertIn("crashed [x]", self.blocks("result")[-1].text)
            self.assertIn("code 8", self.blocks("error")[-1].details)
            self.assertIsNone(self.app.process)

    async def test_copy_and_paste(self):
        async with self.app.run_test() as pilot:
            self.copied.append("one\r\ntwo\x1b")
            await pilot.press("ctrl+v")
            self.assertEqual(self.app.prompt.text, "one\ntwo")
            await pilot.press("ctrl+a", "ctrl+c")
            self.assertEqual(self.copied[-1], "one\ntwo")
            await pilot.press("ctrl+x")
            self.assertEqual(self.app.prompt.text, "")
            self.copied.append(f'"{self.root / "rules.json"}"')  # a copied path becomes a file
            await pilot.press("ctrl+v")
            self.assertEqual((self.app.prompt.text, self.app.files), ("", [str(self.root / "rules.json")]))

            self.copied.append("right")
            await pilot.click("#prompt", button=3)
            self.assertEqual(self.app.prompt.text, "right")
            self.app.prompt.write("")
            self.app.add("result", "the **answer**")
            await pilot.pause()
            self.app.run_command("copy")
            self.assertEqual(self.copied[-1], "the **answer**")

    async def test_copying_from_the_feed(self):
        for button in (None, 3):
            with self.subTest(button=button):
                self.app = opencoma.OpenComa(self.root, Fake)
                async with self.app.run_test() as pilot:
                    block = self.app.add("info", "hello world")
                    await self.settle(pilot)
                    await pilot.mouse_down(block.body, offset=(0, 0))
                    await pilot.hover(block.body, offset=(5, 0))
                    await pilot.mouse_up(block.body, offset=(5, 0))
                    await pilot.pause()
                    if button:
                        await pilot.click(block.body, button=3)
                    else:
                        await pilot.press("ctrl+c")
                    self.assertIn(self.copied[-1], ("hello", "hello "))
                    self.assertEqual(self.app.prompt.text, "")
                    self.copied.append("")

    async def test_right_click_never_allows(self):
        async with self.app.run_test() as pilot:
            p = await self.start(pilot)
            await self.ask(pilot, p)
            await pilot.click(opencoma.Choice, button=3)
            self.assertEqual(p.sent, [])
            await pilot.click(opencoma.Choice)
            self.assertEqual(p.sent, [(7, "once")])

    async def test_adding_files(self):
        file = self.root / "a b [1] é.txt"
        file.write_text("x")
        async with self.app.run_test() as pilot:
            for path in (f'"{file}"', str(self.root / "missing")):
                self.app.prompt.write(f"/file {path}")
                await pilot.pause()
                await pilot.press("enter")
            self.assertEqual(self.app.files, [str(file)])
            p = await self.start(pilot)
            self.assertEqual((p.files, self.app.files), ([str(file)], []))

    async def test_does_not_start_when_something_is_missing(self):
        with mock.patch.object(records, "status", lambda root: [("API key", "not saved", "key")]):
            async with self.app.run_test() as pilot:
                self.assertIsNone(await self.start(pilot))
                self.assertIn("/key", self.blocks("warning")[0].text)

    def test_clean(self):
        self.assertEqual(clean("a\x00\x1b\r\x9b\u2066b\n\té"), "ab\n\té")


if __name__ == "__main__":
    unittest.main()
