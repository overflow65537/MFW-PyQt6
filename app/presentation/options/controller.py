"""Public option commands are addressed to the controller visible at event time."""


class ControllerViewModel:
    def __init__(self, options):
        self.options = options
        self.profiles = options.controllers()
        self.methods = options.controller_methods()
        self.binding = options.binding
        self.profile = self._find(self.binding.controller)

    def _find(self, name):
        return next(
            (profile for profile in self.profiles if profile.name == name), None
        )

    @property
    def current(self):
        return self.binding == self.options.binding

    def select(self, name):
        profile = self._find(name)
        if not profile or not self.options.update_controller_selection(
            self.binding, name
        ):
            return False
        self.binding = self.options.binding
        self.profile = profile
        return True

    def visible_fields(self, advanced):
        if self.profile is None:
            return ()
        return self.profile.fields + (self.profile.advanced if advanced else ())

    def values(self):
        values = self.options.agent_values(self.binding)
        if self.profile:
            values.update(self.options.controller_values(self.binding, self.profile))
        return values

    def change(self, name, value):
        if name in ("gpu", "agent_timeout", "agent_embedded", "custom"):
            return self.options.update_controller_options(self.binding, name, value)
        return self.options.update_controller_field(self.binding, name, value)

    def choose_device(self, name, device):
        return self.options.update_controller_device(self.binding, name, device)
