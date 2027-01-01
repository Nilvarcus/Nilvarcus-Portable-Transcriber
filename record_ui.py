"""Microphone and transcript library UI, mixed into the main application.

All Tk work happens on the main thread. Audio and model work report through
an isolated queue; microphone WAVs are never stored in the portable library.
"""
from datetime import datetime, timezone
import json
import os
import queue
import sys
import threading
import textwrap
import uuid
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

import app_storage
from ui_theme import Theme, attach_hover_text_color, keyboard_control

# Input meter: quieter blocks count as silence, so a muted or inactive
# microphone can say so on the Record tab.
SILENCE_FLOOR = 0.001  # ≈ -60 dBFS
SILENCE_HINT_SECONDS = 3.0


class RecordMixin:
    def _init_record_ui(self):
        self._record_queue = queue.Queue()
        self._mic_state = 'idle'
        self._capture = None
        self._mic_thread = None
        self._closing = False
        self._mic_path = None
        self._pending_entry = None
        self._mic_entry = None
        self._mic_started = None
        self._mic_signal_seen = False
        self._mic_signal_hinted = False
        self._mic_level_value = 0.0
        self._mic_level_color = Theme.BG_ENTRY
        self._mic_duration = 0
        self._mic_id = None
        self._discard_requested = False
        self._mic_input = 'default'
        self._history = None
        self._library_entries = []
        self._library_selected = None
        self._library_row_buttons = {}
        self._library_row_frames = {}
        self._library_row_strips = {}
        self._library_load_failed = False
        self._history_more = False
        self._settings_store = app_storage.SettingsStore(Path(self._app_data_dir) / 'settings.json')
        self._load_portable_settings()
        self._build_record_tab()
        self._build_library_tab()
        self._refresh_library()
        self.after(100, self._poll_record_queue)

    @property
    def _mic_busy(self):
        return self._mic_state in ('recording', 'stopping', 'discarding', 'transcribing', 'saving')

    def _load_portable_settings(self):
        import warnings
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always', app_storage.SettingsWarning)
                settings = self._settings_store.load()
            if caught:
                self.after(100, lambda: messagebox.showwarning('Settings', str(caught[0].message), parent=self))
        except app_storage.StorageError as exc:
            settings = dict(app_storage.DEFAULT_SETTINGS)
            self.after(100, lambda e=str(exc): messagebox.showwarning('Settings', e, parent=self))
        self.model_var.set(settings['model'])
        self.device_var.set({'auto': 'Auto', 'cuda': 'NVIDIA GPU', 'cpu': 'CPU'}.get(settings['device'], 'Auto'))
        self.prompt_var.set(settings['prompt'])
        self.vtt_var.set(settings['vtt'])
        self._mic_input = settings['input_device']

    def _settings_extra_controls(self, parent, variables):
        row = ctk.CTkFrame(parent, fg_color='transparent', corner_radius=0)
        row.grid(row=4, column=0, sticky='ew', padx=12, pady=8)
        row.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            row, text='Recording microphone', font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor='w',
        ).grid(row=0, column=0, padx=(0, 10), sticky='w')

        choices = {'Windows system default': 'default'}
        availability_error = None
        try:
            import mic_capture
            for device in mic_capture.list_input_devices():
                identity = json.dumps([device.host_api, device.name], ensure_ascii=False)
                host_label = textwrap.shorten(str(device.host_api), width=14, placeholder='…')
                name = ' '.join(str(device.name).split())
                name_width = max(10, 38 - len(host_label) - 3)
                if len(name) > name_width:
                    name = name[:name_width - 1].rstrip() + '…'
                label = f'{name} — {host_label}'
                base_label = label
                suffix = 2
                while label in choices:
                    tail = f' ({suffix})'
                    label = textwrap.shorten(base_label, width=38 - len(tail), placeholder='…') + tail
                    suffix += 1
                choices[label] = identity
        except Exception as exc:
            availability_error = str(exc)

        current = next((label for label, value in choices.items() if value == self._mic_input), None)
        if current is None:
            current = 'Previously selected device unavailable — reselect'
            choices[current] = self._mic_input
        variables['input_device'] = tk.StringVar(value=current)
        self._input_choices = choices
        combo = ctk.CTkOptionMenu(
            row, variable=variables['input_device'], values=list(choices),
            width=270, height=30, font=Theme.FONT_SMALL,
            dropdown_font=Theme.FONT_SMALL, dynamic_resizing=False, anchor='w',
            fg_color=Theme.BG_ENTRY, button_color=Theme.GREY,
            button_hover_color=Theme.GREY_HOVER,
            dropdown_fg_color=Theme.BG_SURFACE,
            dropdown_hover_color=Theme.BG_PANEL_RAISED,
            dropdown_text_color=Theme.TEXT_BRIGHT,
            text_color=Theme.TEXT_BRIGHT,
            text_color_disabled=Theme.TEXT_DISABLED,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        combo.grid(row=0, column=1, sticky='ew')
        keyboard_control(combo, combo._clicked, choose=combo._dropdown_callback)
        if availability_error:
            ctk.CTkLabel(
                parent, text=f'Microphone list unavailable: {availability_error}',
                font=Theme.FONT_SMALL, text_color=Theme.RED,
                anchor='w', wraplength=370,
            ).grid(row=5, column=0, padx=12, pady=(0, 4), sticky='ew')

    def _build_record_tab(self):
        tab = self.record_tab
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_rowconfigure(1, weight=1)

        controls = ctk.CTkFrame(
            tab, fg_color=Theme.BG_SURFACE, corner_radius=Theme.RADIUS_PANEL,
            border_width=1, border_color=Theme.DIVIDER,
        )
        controls.grid(row=0, column=0, sticky='ew', padx=8, pady=(8, 6))
        controls.grid_columnconfigure(0, weight=1)
        controls.grid_columnconfigure(1, weight=1)
        ctk.CTkFrame(
            controls, height=2, fg_color=Theme.TEXT_BRIGHT, corner_radius=0,
        ).grid(row=0, column=0, columnspan=2, sticky='ew')
        ctk.CTkLabel(
            controls, text='Record', font=Theme.FONT_TITLE,
            text_color=Theme.TEXT_BRIGHT, anchor='center', height=24,
        ).grid(row=1, column=0, columnspan=2, padx=12, pady=(4, 0), sticky='ew')
        ctk.CTkLabel(
            controls, text='Capture a voice note and save its transcript to your library.',
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM,
            anchor='center', wraplength=620, height=16,
        ).grid(row=2, column=0, columnspan=2, padx=12, pady=(0, 2), sticky='ew')

        self.record_button = ctk.CTkButton(
            controls, text='Record', command=self._record_action,
            width=176, height=38, font=Theme.FONT_BUTTON,
            fg_color=Theme.TEXT_BRIGHT, hover_color=Theme.ACCENT,
            text_color=Theme.ON_ACCENT,
            border_width=1, border_color=Theme.TEXT_BRIGHT,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.record_button.grid(row=3, column=0, sticky='e', padx=(12, 8), pady=(0, 2))
        keyboard_control(self.record_button, self.record_button.invoke)
        timer = ctk.CTkFrame(controls, fg_color='transparent', corner_radius=0)
        timer.grid(row=3, column=1, sticky='w', padx=(8, 12), pady=(0, 2))
        ctk.CTkLabel(
            timer, text='Recording time', font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, height=14,
        ).pack(anchor='w')
        digits = ctk.CTkFrame(timer, fg_color='transparent', corner_radius=0)
        digits.pack(anchor='w')
        self.mic_timer = ctk.CTkLabel(
            digits, text='00:00', font=Theme.FONT_TIMER,
            text_color=Theme.TEXT_BRIGHT, height=26,
        )
        self.mic_timer.pack(side='left')
        self.mic_level = ctk.CTkProgressBar(
            digits, width=110, height=8, corner_radius=Theme.RADIUS_CONTROL,
            fg_color=Theme.BG_ENTRY, border_width=0,
            progress_color=Theme.BG_ENTRY,
        )
        self.mic_level.pack(side='left', padx=(10, 0), pady=9)
        self.mic_level.set(0.0)

        secondary = ctk.CTkFrame(controls, fg_color='transparent', corner_radius=0)
        secondary.grid(row=4, column=0, columnspan=2, padx=12, pady=(0, 1), sticky='w')
        self.discard_button = ctk.CTkButton(
            secondary, text='Discard', command=self._discard_mic,
            state='disabled', width=96, height=28, font=Theme.FONT_BUTTON_SMALL,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.discard_button.pack(side='left', padx=(0, 8))
        keyboard_control(self.discard_button, self.discard_button.invoke)
        self.retry_button = ctk.CTkButton(
            secondary, text='Retry', command=self._retry_mic,
            state='disabled', width=96, height=28, font=Theme.FONT_BUTTON_SMALL,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.retry_button.pack(side='left')
        keyboard_control(self.retry_button, self.retry_button.invoke)
        self.mic_status = ctk.CTkLabel(
            controls, text='Ready. First model setup may need internet.',
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_SECONDARY,
            anchor='w', wraplength=620, height=20,
        )
        self.mic_status.grid(row=5, column=0, columnspan=2, sticky='ew', padx=12, pady=(1, 0))
        ctk.CTkLabel(
            controls, text='Recording uses the Batch model and device.',
            font=Theme.FONT_SMALL, text_color=Theme.TEXT_DIM,
            anchor='w', wraplength=620, height=16,
        ).grid(row=6, column=0, columnspan=2, sticky='ew', padx=12, pady=(0, 4))

        transcript = ctk.CTkFrame(
            tab, fg_color=Theme.BG_SURFACE, corner_radius=Theme.RADIUS_PANEL,
            border_width=1, border_color=Theme.DIVIDER,
        )
        transcript.grid(row=1, column=0, sticky='nsew', padx=8, pady=(0, 8))
        transcript.grid_rowconfigure(2, weight=1)
        transcript.grid_columnconfigure(0, weight=1)
        ctk.CTkFrame(
            transcript, height=2, fg_color=Theme.TEXT_BRIGHT, corner_radius=0,
        ).grid(row=0, column=0, columnspan=2, sticky='ew')
        ctk.CTkLabel(
            transcript, text='Transcript', font=Theme.FONT_SUBTITLE,
            text_color=Theme.TEXT_BRIGHT, anchor='w', height=22,
        ).grid(row=1, column=0, padx=12, pady=(5, 2), sticky='w')
        self.mic_copy = ctk.CTkButton(
            transcript, text='Copy transcript', command=self._copy_current,
            state='disabled', width=138, height=26, font=Theme.FONT_BUTTON_SMALL,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.mic_copy.grid(row=1, column=1, padx=(4, 10), pady=(4, 2), sticky='e')
        keyboard_control(self.mic_copy, self.mic_copy.invoke)
        self.mic_text = ctk.CTkTextbox(
            transcript, wrap='word', font=Theme.FONT_BODY,
            fg_color=Theme.BG_WINDOW, border_color=Theme.DIVIDER,
            border_width=1, corner_radius=0,
            text_color=Theme.TEXT_BRIGHT,
        )
        self.mic_text.grid(row=2, column=0, columnspan=2, sticky='nsew', padx=10, pady=(0, 10))
        self.mic_text.configure(state='disabled')

    def _build_library_tab(self):
        tab = self.library_tab
        tab.grid_columnconfigure(0, weight=1)
        tab.grid_columnconfigure(1, weight=2)
        tab.grid_rowconfigure(0, weight=1)
        left = ctk.CTkFrame(
            tab, fg_color=Theme.BG_SURFACE, corner_radius=Theme.RADIUS_PANEL,
            border_width=1, border_color=Theme.DIVIDER,
        )
        left.grid(row=0, column=0, sticky='nsew', padx=6, pady=6)
        left.grid_rowconfigure(2, weight=1)
        left.grid_columnconfigure(0, weight=1)
        ctk.CTkFrame(
            left, height=2, fg_color=Theme.TEXT_BRIGHT, corner_radius=0,
        ).grid(row=0, column=0, sticky='ew')
        ctk.CTkLabel(
            left, text='Recordings', font=Theme.FONT_SUBTITLE,
            text_color=Theme.TEXT_BRIGHT, anchor='w',
        ).grid(row=1, column=0, padx=10, pady=(9, 5), sticky='ew')
        self.library_list = ctk.CTkScrollableFrame(
            left, fg_color='transparent', corner_radius=0,
            scrollbar_fg_color=Theme.BG_WINDOW,
            scrollbar_button_color=Theme.DIVIDER,
            scrollbar_button_hover_color=Theme.BORDER_STRONG,
        )
        self.library_list.grid(row=2, column=0, sticky='nsew', padx=(5, 0))
        self.library_more = ctk.CTkButton(
            left, text='Load more', command=self._load_more,
            height=30, font=Theme.FONT_BUTTON_SMALL,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.library_more.grid(row=3, column=0, sticky='ew', padx=8, pady=(5, 8))
        keyboard_control(self.library_more, self.library_more.invoke)

        right = ctk.CTkFrame(tab, fg_color='transparent', corner_radius=0)
        right.grid(row=0, column=1, sticky='nsew', padx=6, pady=6)
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)
        actions = ctk.CTkFrame(right, fg_color='transparent', corner_radius=0)
        actions.grid(row=0, column=0, sticky='ew')
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            actions, text='Transcript', font=Theme.FONT_SUBTITLE,
            text_color=Theme.TEXT_BRIGHT, anchor='w',
        ).grid(row=0, column=0, sticky='w', padx=(2, 6), pady=(4, 3))
        self.library_copy = ctk.CTkButton(
            actions, text='Copy transcript', command=self._copy_library,
            state='disabled', width=136, height=28, font=Theme.FONT_BUTTON_SMALL,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.BTN_SURFACE_HOVER,
            text_color=Theme.TEXT_BRIGHT, text_color_disabled=Theme.TEXT_DISABLED,
            border_width=1, border_color=Theme.BORDER_STRONG,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.library_copy.grid(row=0, column=1, padx=(0, 6), pady=2)
        keyboard_control(self.library_copy, self.library_copy.invoke)
        self.library_delete = ctk.CTkButton(
            actions, text='Delete', command=self._delete_library,
            state='disabled', width=74, height=28, font=Theme.FONT_BUTTON_SMALL,
            fg_color=Theme.BTN_SURFACE, hover_color=Theme.RED_HOVER,
            border_width=1, border_color=Theme.RED,
            text_color=Theme.RED, text_color_disabled=Theme.TEXT_DISABLED,
            corner_radius=Theme.RADIUS_CONTROL,
        )
        self.library_delete.grid(row=0, column=2, pady=2)
        keyboard_control(self.library_delete, self.library_delete.invoke)
        attach_hover_text_color(self.library_delete, normal=Theme.RED, hover=Theme.ON_ACCENT)
        self.library_text = ctk.CTkTextbox(
            right, wrap='word', font=Theme.FONT_BODY,
            fg_color=Theme.BG_WINDOW, border_color=Theme.DIVIDER,
            border_width=1, corner_radius=0,
            text_color=Theme.TEXT_BRIGHT,
        )
        self.library_text.grid(row=1, column=0, sticky='nsew', pady=5)
        self._replace_text(self.library_text, 'Select a transcript to preview it')
        self.library_status = ctk.CTkLabel(
            right, text='', font=Theme.FONT_SMALL,
            text_color=Theme.TEXT_DIM, anchor='w', wraplength=400,
        )
        self.library_status.grid(row=2, column=0, sticky='ew')

    def _set_mic_status(self, text, tone=None):
        text = str(text)
        actual_width = self.mic_status.winfo_width()
        width = max(280, min(620, actual_width - 20)) if actual_width > 1 else 520
        columns = max(28, width // 6)
        lines = textwrap.wrap(text, width=columns, break_long_words=True, break_on_hyphens=False)
        height = max(20, 16 * max(1, len(lines)))
        color = {'error': Theme.RED, 'warning': Theme.AMBER}.get(tone, Theme.TEXT_SECONDARY)
        self.mic_status.configure(text=text, wraplength=width, height=height, text_color=color)

    @staticmethod
    def _replace_text(widget, text):
        widget.configure(state='normal')
        widget.delete('1.0', 'end')
        widget.insert('1.0', text)
        widget.configure(state='disabled')

    def _copy_text(self, text, button):
        if not text:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            button.configure(text='Copied')
            self.after(1800, lambda: button.configure(text='Copy transcript'))
        except Exception as exc:
            messagebox.showerror('Clipboard', str(exc), parent=self)

    def _copy_current(self):
        if self._mic_entry:
            self._copy_text(self._mic_entry.text, self.mic_copy)

    def _copy_library(self):
        if self._library_selected:
            self._copy_text(self._library_selected.text, self.library_copy)

    def _get_history(self):
        if self._history is None:
            self._history = app_storage.HistoryStore(Path(self._app_data_dir) / 'transcripts.sqlite3')
        return self._history

    def _refresh_library(self):
        self._library_entries = []
        self._load_more()

    def _load_more(self):
        try:
            entries = self._get_history().list(limit=51, offset=len(self._library_entries))
            self._library_entries.extend(entries[:50])
            self._history_more = len(entries) > 50
        except Exception as exc:
            self._library_load_failed = True
            self._history_more = False
            self.library_status.configure(text=f'Library unavailable: {exc}', text_color=Theme.RED)
        else:
            self._library_load_failed = False
            self.library_status.configure(text='', text_color=Theme.TEXT_DIM)
        self._draw_library()

    def _draw_library(self):
        self._library_row_buttons = {}
        self._library_row_frames = {}
        self._library_row_strips = {}
        for child in self.library_list.winfo_children():
            child.destroy()
        if not self._library_entries:
            if not self._library_load_failed:
                ctk.CTkLabel(
                    self.library_list, text='No recordings yet',
                    font=Theme.FONT_BODY, text_color=Theme.TEXT_DIM,
                    anchor='center', wraplength=180,
                ).pack(fill='x', padx=8, pady=24)
            self.library_more.configure(state='normal' if self._history_more else 'disabled')
            return

        selected_id = getattr(self._library_selected, 'id', None)
        for entry in self._library_entries:
            local = entry.captured_at.astimezone().strftime('%Y-%m-%d %H:%M')
            seconds = int(entry.duration_seconds)
            preview = textwrap.shorten(' '.join(entry.text.split()), width=26, placeholder='…')
            selected = entry.id == selected_id
            row = ctk.CTkFrame(
                self.library_list,
                fg_color=Theme.ACCENT_TINT if selected else Theme.BG_PANEL_RAISED,
                corner_radius=0,
            )
            row.pack(fill='x', padx=3, pady=2)
            row.grid_columnconfigure(1, weight=1)
            strip = ctk.CTkFrame(
                row, width=2, height=56,
                fg_color=Theme.ACCENT if selected else Theme.BG_ENTRY,
                corner_radius=0,
            )
            strip.grid(row=0, column=0, sticky='ns')
            button = ctk.CTkButton(
                row,
                text=f'{local}  {seconds // 60:02}:{seconds % 60:02}\n{preview}',
                anchor='w', height=56, font=Theme.FONT_ROW,
                fg_color=Theme.ACCENT_TINT if selected else Theme.BG_PANEL_RAISED,
                hover_color=Theme.ACCENT_TINT if selected else Theme.BTN_SURFACE_HOVER,
                text_color=Theme.TEXT_BRIGHT if selected else Theme.TEXT_SECONDARY,
                corner_radius=0,
                border_width=0,
                command=lambda item=entry: self._select_library(item),
            )
            button.grid(row=0, column=1, sticky='ew')
            self._library_row_buttons[entry.id] = button
            self._library_row_frames[entry.id] = row
            self._library_row_strips[entry.id] = strip
            keyboard_control(button, button.invoke, scroll=self.library_list)
        self.library_more.configure(state='normal' if self._history_more else 'disabled')

    def _select_library(self, entry):
        self._library_selected = entry
        self._replace_text(self.library_text, entry.text)
        self.library_copy.configure(state='normal')
        self.library_delete.configure(state='normal')
        for entry_id, button in self._library_row_buttons.items():
            selected = entry_id == entry.id
            button.configure(
                fg_color=Theme.ACCENT_TINT if selected else Theme.BG_PANEL_RAISED,
                hover_color=Theme.ACCENT_TINT if selected else Theme.BTN_SURFACE_HOVER,
                text_color=Theme.TEXT_BRIGHT if selected else Theme.TEXT_SECONDARY,
            )
            row = self._library_row_frames.get(entry_id)
            if row is not None:
                row.configure(fg_color=Theme.ACCENT_TINT if selected else Theme.BG_PANEL_RAISED)
            strip = self._library_row_strips.get(entry_id)
            if strip is not None:
                strip.configure(fg_color=Theme.ACCENT if selected else Theme.BG_ENTRY)

    def _delete_library(self):
        entry = self._library_selected
        if not entry or not messagebox.askyesno('Delete transcript', 'Permanently delete this transcript?', parent=self):
            return
        try:
            if not self._get_history().delete(entry.id):
                raise app_storage.StorageError('Transcript was not found; nothing was deleted.')
        except Exception as exc:
            messagebox.showerror('Delete failed', str(exc), parent=self)
            return
        self._library_selected = None
        self._replace_text(self.library_text, 'Select a transcript to preview it')
        self.library_copy.configure(state='disabled')
        self.library_delete.configure(state='disabled')
        self._refresh_library()

    def _set_mic_level(self, level):
        """Smooth a freshly read peak level into the input meter."""
        try:
            level = max(0.0, min(1.0, float(level)))
        except (TypeError, ValueError):
            level = 0.0
        current = self._mic_level_value
        self._apply_mic_level(level if level >= current else current * 0.5)

    def _apply_mic_level(self, value):
        value = max(0.0, min(1.0, value))
        # Silence leaves the fill invisible, so an idle meter is just its track.
        color = (Theme.RED if value >= 0.95
                 else Theme.AMBER if value >= 0.75
                 else Theme.GREEN if value > 0
                 else Theme.BG_ENTRY)
        if value == self._mic_level_value and color == self._mic_level_color:
            return
        self._mic_level_value = value
        self._mic_level_color = color
        self.mic_level.configure(progress_color=color)
        self.mic_level.set(value)

    def _reset_mic_level(self):
        self._apply_mic_level(0.0)

    def _mic_controls(self):
        state = self._mic_state
        batch = bool(getattr(self, '_batch_running', False))
        apply_batch_input_state = getattr(self, '_apply_batch_input_state', None)
        if callable(apply_batch_input_state):
            apply_batch_input_state(self._mic_busy or batch)
        else:
            self.settings_button.configure(state='disabled' if self._mic_busy or batch else 'normal')
        self.record_button.configure(text='Stop & Transcribe' if state == 'recording' else 'Record',
                                     state='normal' if state == 'recording' or (state == 'idle' and not batch) else 'disabled')
        self.discard_button.configure(state='normal' if state in ('recording', 'failed', 'unsaved') else 'disabled')
        self.retry_button.configure(text='Retry save' if state == 'unsaved' else 'Retry',
                                    state='normal' if state in ('failed', 'unsaved') and not batch else 'disabled')
        # An active batch owns the Cancel button, including the disabled
        # state while cancellation is in progress.
        if not batch and hasattr(self, 'transcribe_btn'):
            self.transcribe_btn.configure(state='disabled' if self._mic_busy else 'normal')
        if state != 'recording':
            self._reset_mic_level()

    def _record_action(self):
        if self._mic_state == 'recording':
            self._mic_state = 'stopping'
            self._set_mic_status('Finishing recording…')
            self._capture.request_stop()
            self._mic_controls()
            return
        if self._mic_state != 'idle' or getattr(self, '_batch_running', False):
            return
        if self._mic_path and not self._remove_mic_audio():
            return
        try:
            import mic_capture
            identity = None if self._mic_input == 'default' else tuple(json.loads(self._mic_input))
            self._mic_started = datetime.now(timezone.utc)
            self._discard_requested = False
            self._mic_signal_seen = False
            self._mic_signal_hinted = False
            self._mic_id = str(uuid.uuid4())
            self._mic_duration = 0
            self._capture = mic_capture.MicrophoneCapture(identity=identity,
                callback=lambda result: self._record_queue.put(('capture', result)))
            self._mic_state = 'recording'
            self._set_mic_status('Recording…')
            self.mic_timer.configure(text='00:00')
            self._reset_mic_level()
            self._capture.start()
            self._mic_controls()
        except Exception as exc:
            self._mic_state = 'idle'
            self._set_mic_status(f'Cannot start recording: {exc}', tone='error')
            self._mic_controls()

    def _discard_mic(self):
        if self._mic_state == 'recording':
            self._mic_state = 'discarding'
            self._set_mic_status('Discarding recording…')
            self._request_capture_discard()
        elif self._mic_state == 'failed':
            self._remove_mic_audio()
            self._mic_state = 'idle'
            self._set_mic_status('Recording discarded.')
        elif self._mic_state == 'unsaved':
            if not messagebox.askyesno('Discard unsaved transcript', 'Discard this unsaved transcript?', parent=self):
                return
            self._pending_entry = None
            self._mic_state = 'idle'
            self._set_mic_status('Unsaved transcript discarded from pending items.')
        self._mic_controls()

    @staticmethod
    def _format_mic_time(seconds):
        seconds = int(seconds)
        return f'{seconds // 60:02}:{seconds % 60:02}'

    def _request_capture_discard(self):
        self._discard_requested = True
        try:
            self._capture.request_discard()
        except Exception:
            # Capture may have reached its time limit before the GUI dequeues it.
            if self._capture.result is None:
                raise

    def _remove_mic_audio(self):
        if self._mic_path:
            try:
                os.unlink(self._mic_path)
                self._mic_path = None
            except FileNotFoundError:
                self._mic_path = None
            except OSError as exc:
                messagebox.showerror('Temporary audio cleanup failed',
                    f'Could not remove {self._mic_path}: {exc}\nThe app will retry before another recording or exit.', parent=self)
                return False
        return True

    def _retry_mic(self):
        if getattr(self, '_batch_running', False):
            return
        if self._mic_state == 'failed':
            self._start_mic_inference()
        elif self._mic_state == 'unsaved':
            self._start_mic_save(self._pending_entry)

    def _start_mic_inference(self, automatic=False, limit_minutes=0):
        self._mic_state = 'transcribing'
        # Record follows whatever Batch has selected (all four models); the
        # values are snapshotted on the main thread before the worker starts.
        model_id = self.model_var.get()
        label = {'large-v3': 'Large-v3', 'turbo': 'Turbo', 'orukeet': 'Orukeet',
                 'cohere-nano': 'Cohere Nano'}.get(model_id, model_id)
        if automatic:
            self._set_mic_status(f'Reached the {limit_minutes}-minute recording limit; transcribing…')
        else:
            self._set_mic_status(f'Preparing {label}; first run may need internet…')
        self._mic_controls()
        device = {'Auto': 'auto', 'NVIDIA GPU': 'cuda', 'CPU': 'cpu'}.get(self.device_var.get(), 'auto')
        prompt_hint = self.prompt_var.get()
        path = self._mic_path
        def status_progress(done, total):
            self._record_queue.put(('status',
                f'Transcribing: {done:.0f} / {total:.0f} seconds' if total else f'Transcribing: {done:.0f} seconds'))
        def work():
            model = None
            try:
                import transcribe_wav
                if model_id in transcribe_wav.NATIVE_MODELS:
                    model, _ = transcribe_wav.load_model(model_id, 'auto', device=device,
                        app_dir=self._app_dir, setup_status=lambda s: self._record_queue.put(('status', s)))
                    segments = model.transcribe(path, progress_callback=status_progress)
                else:
                    if not getattr(sys, 'frozen', False):
                        # Same dependency guard as Batch, on the worker thread.
                        try:
                            import faster_whisper  # noqa: F401
                        except Exception:
                            prep = getattr(self, '_prepare_source_deps', None)
                            if not callable(prep) or not prep(
                                    lambda m: self._record_queue.put(('status', m))):
                                raise RuntimeError('Dependency setup failed — run Transcribe_WAVs.bat once, then retry.')
                    model, compute_used = transcribe_wav.load_model(model_id, 'auto')
                    prompt, _, _ = transcribe_wav.compose_prompt(prompt_hint)
                    segments = transcribe_wav.transcribe_audio_segments(
                        model, compute_used, path, prompt=prompt, progress_callback=status_progress)
                text = '\n'.join(s['text'].strip() for s in segments if s.get('text', '').strip())
                self._record_queue.put(('transcribed', text))
            except Exception as exc:
                self._record_queue.put(('inference_error', str(exc)))
            finally:
                if model is not None:
                    try:
                        model.close()
                    except Exception:
                        pass
                self._record_queue.put(('inference_finished', None))
        self._mic_result = None
        self._mic_thread = threading.Thread(target=work, daemon=True, name='mic-transcription')
        self._mic_thread.start()

    def _start_mic_save(self, entry):
        self._mic_state = 'saving'
        self._set_mic_status('Saving transcript…')
        self._mic_controls()
        def work():
            try:
                # Open on worker so SQLite errors never prevent displaying text.
                app_storage.HistoryStore(Path(self._app_data_dir) / 'transcripts.sqlite3').save(entry)
                self._record_queue.put(('saved', None))
            except Exception as exc:
                self._record_queue.put(('save_error', str(exc)))
        self._mic_thread = threading.Thread(target=work, daemon=True, name='transcript-save')
        self._mic_thread.start()

    def _poll_record_queue(self):
        try:
            while True:
                kind, payload = self._record_queue.get_nowait()
                if kind == 'status':
                    self._set_mic_status(payload)
                elif kind == 'capture':
                    self._mic_duration = payload.duration
                    self._mic_path = payload.path
                    self._capture = None
                    if self._discard_requested:
                        self._remove_mic_audio()
                        self._mic_state = 'idle'
                        self._set_mic_status('Recording discarded.')
                    elif payload.error:
                        self._mic_state = 'idle'
                        self._set_mic_status(payload.error, tone='error')
                    elif payload.discarded:
                        self._mic_state = 'idle'
                        self._set_mic_status('Recording discarded.')
                    elif payload.duration <= 0:
                        self._remove_mic_audio()
                        self._mic_state = 'idle'
                        self._set_mic_status('No speech detected.', tone='warning')
                    else:
                        # The live poll stops with the capture, so pin the timer to
                        # the take's real length instead of its last 100ms tick.
                        self.mic_timer.configure(text=self._format_mic_time(payload.duration))
                        import mic_capture
                        self._start_mic_inference(
                            automatic=payload.automatic,
                            limit_minutes=mic_capture.MAX_DURATION_SECONDS // 60)
                    self._mic_controls()
                elif kind == 'transcribed':
                    self._mic_result = ('ok', payload)
                elif kind == 'inference_error':
                    self._mic_result = ('error', payload)
                elif kind == 'inference_finished':
                    result, value = self._mic_result or ('error', 'Worker returned no result')
                    if result == 'error':
                        self._mic_state = 'failed'
                        self._set_mic_status(f'Transcription failed: {value}. Retry or discard recording.', tone='error')
                    else:
                        self._remove_mic_audio()
                        if not value:
                            self._mic_state = 'idle'
                            self._set_mic_status('No speech detected.', tone='warning')
                        else:
                            entry = app_storage.Transcription(self._mic_id, self._mic_started, self._mic_duration, value)
                            self._mic_entry = self._pending_entry = entry
                            self._replace_text(self.mic_text, value)
                            self.mic_copy.configure(state='normal')
                            self._start_mic_save(entry)
                    self._mic_controls()
                elif kind == 'saved':
                    self._pending_entry = None
                    self._mic_state = 'idle'
                    self._set_mic_status('Transcript saved.')
                    self._refresh_library()
                    self._mic_controls()
                elif kind == 'save_error':
                    self._mic_state = 'unsaved'
                    self._set_mic_status(f'Not saved: {payload}. Copy or retry save.', tone='error')
                    self._mic_controls()
        except queue.Empty:
            pass
        if self._mic_state == 'recording' and self._capture:
            self.mic_timer.configure(text=self._format_mic_time(self._capture.duration))
            level = self._capture.level
            self._set_mic_level(level)
            if level > SILENCE_FLOOR:
                self._mic_signal_seen = True
                if self._mic_signal_hinted:
                    self._mic_signal_hinted = False
                    self._set_mic_status('Recording…')
            elif not self._mic_signal_seen and not self._mic_signal_hinted and self._mic_started:
                elapsed = (datetime.now(timezone.utc) - self._mic_started).total_seconds()
                if elapsed >= SILENCE_HINT_SECONDS:
                    self._mic_signal_hinted = True
                    self._set_mic_status('Recording — no signal from the microphone yet. '
                                         'Check the selected microphone in Settings.', tone='warning')
        self.after(100, self._poll_record_queue)
