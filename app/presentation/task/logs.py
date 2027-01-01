"""A receiver per binding also rejects deliveries already queued before disconnect."""

from PySide6.QtCore import QObject, Signal, Slot


class _Subscription(QObject):
    def __init__(self, binding, store):
        super().__init__(binding)
        self.binding = binding
        self.store = store
        added = store.task_entry_added if binding.task_panel else store.entry_added
        self.connections = (
            added.connect(self.append),
            store.cleared.connect(self.clear),
            store.resized.connect(self.replay),
        )
        if binding.task_panel:
            self.connections += (store.image_changed.connect(self.image_changed),)

    def detach(self):
        for connection in self.connections:
            QObject.disconnect(connection)
        self.deleteLater()

    @Slot(object)
    def append(self, entry):
        if self.binding.current is self:
            self.binding.added.emit(entry)

    @Slot(object, object)
    def image_changed(self, old, png):
        if self.binding.current is self:
            self.binding.image_changed.emit(old, png)

    @Slot()
    def replay(self):
        if self.binding.current is self:
            self.binding.reset.emit(self.store.entries)

    @Slot()
    def clear(self):
        if self.binding.current is self:
            self.binding.reset.emit(())


class RuntimeLogBinding(QObject):
    reset = Signal(object)
    added = Signal(object)
    image_changed = Signal(object, object)

    def __init__(self, runtime, signals, parent=None, *, task_panel=False):
        super().__init__(parent)
        self.runtime = runtime
        self.task_panel = task_panel
        self.current = None
        signals.active_runtime_changed.connect(self.bind)

    @Slot()
    def bind(self):
        store = self.runtime.logs
        if self.current is not None:
            if self.current.store is store:
                return
            old, self.current = self.current, None
            old.detach()
        self.current = _Subscription(self, store)
        self.current.replay()

    @property
    def visible_limit(self):
        store = self.current.store if self.current else self.runtime.logs
        return store.visible_limit

    def clear(self):
        if self.current and self.current.store is self.runtime.logs:
            self.current.store.clear()
