"""Flask-WTF forms used by the existing inline dataset and upload workflows.

Per-form CSRF remains enabled. REST JSON endpoints retain their existing,
independent session/header CSRF contract rather than disabling form protection.
"""

from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import (
    BooleanField,
    HiddenField,
    IntegerField,
    PasswordField,
    SelectField,
    SelectMultipleField,
    StringField,
)
from wtforms.validators import (
    AnyOf,
    DataRequired,
    EqualTo,
    InputRequired,
    Length,
    NumberRange,
    Optional,
    Regexp,
    ValidationError,
)

MAX_ID = 2**63 - 1


def clean_label(value):
    return value.strip() if isinstance(value, str) else value


def valid_text(form, field):
    value = field.data or ""
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValidationError("Control characters are not allowed.")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        raise ValidationError("Valid Unicode text is required.") from None


class DatasetCreateForm(FlaskForm):
    name = StringField(
        "Name", filters=[clean_label], validators=[InputRequired(), Length(min=1, max=200), valid_text]
    )
    dataset_key = StringField(
        "Dataset key",
        filters=[clean_label],
        validators=[
            InputRequired(),
            Length(min=1, max=100),
            valid_text,
            Regexp(
                r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\Z",
                message="Use letters, numbers, dot, underscore or hyphen.",
            ),
        ],
    )
    data_mode = SelectField(
        "Data mode",
        choices=[("unverified", "Unverified"), ("real", "Real source"), ("synthetic", "Synthetic source")],
        default="unverified",
        validators=[InputRequired()],
    )
    source_id = IntegerField("Existing source ID", validators=[Optional(), NumberRange(min=1, max=MAX_ID)])


class DatasetRenameForm(FlaskForm):
    name = StringField(
        "Name", filters=[clean_label], validators=[InputRequired(), Length(min=1, max=200), valid_text]
    )


class DatasetDeleteForm(FlaskForm):
    confirmation = BooleanField(
        "Confirm empty dataset deletion",
        false_values=(False, "false", "", "0"),
        validators=[DataRequired(message="Confirm empty dataset deletion.")],
    )


MAX_BATCH_FILES = 50


class UploadForm(FlaskForm):
    dataset_id = IntegerField("Dataset", validators=[InputRequired(), NumberRange(min=1, max=MAX_ID)])
    idempotency_key = StringField(
        "Import reference",
        filters=[clean_label],
        validators=[InputRequired(), Length(min=1, max=100), valid_text],
    )
    file = FileField(
        "Log source file",
        validators=[FileRequired(), FileAllowed(["txt", "log", "csv"], "Upload a TXT, LOG or CSV file.")],
    )
    # Folder analysis: every file of one folder shares a batch; the worker runs the detectors once all
    # of them are imported. Both fields are optional and come together.
    batch_key = StringField(
        "Analysis batch",
        validators=[Optional(), Regexp(r"[a-f0-9]{32}\Z", message="Invalid analysis batch.")],
    )
    batch_total = IntegerField(
        "Files in the batch", validators=[Optional(), NumberRange(min=1, max=MAX_BATCH_FILES)]
    )

    # Optional() stops a field's own chain when it is empty, so each present field checks its partner.
    def validate_batch_key(self, field):
        if self.batch_total.data is None:
            raise ValidationError("Send the analysis batch and its file count together.")

    def validate_batch_total(self, field):
        if not self.batch_key.data:
            raise ValidationError("Send the analysis batch and its file count together.")


# Accounts. Usernames and emails are checked with plain patterns: no extra validation package.
USERNAME = Regexp(
    r"[A-Za-z0-9][A-Za-z0-9._-]{2,99}\Z", message="Use 3-100 letters, numbers, dot, underscore or hyphen."
)
EMAIL = Regexp(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]+\Z", message="Enter a valid email address.")
ROLES = [("staff", "Staff"), ("admin", "Administrator")]


def lower(value):
    return value.strip().lower() if isinstance(value, str) else value


class LoginForm(FlaskForm):
    username = StringField(
        "Username", filters=[clean_label], validators=[InputRequired(), Length(max=100), valid_text]
    )
    password = PasswordField("Password", validators=[InputRequired(), Length(max=1024)])
    portal = HiddenField(default="staff", validators=[AnyOf(["staff", "admin"])])
    next = HiddenField(validators=[Optional(), Length(max=2000)])


class RegisterForm(FlaskForm):
    username = StringField(
        "Username", filters=[clean_label], validators=[InputRequired(), Length(max=100), valid_text, USERNAME]
    )
    email = StringField("Email", filters=[lower], validators=[InputRequired(), Length(max=254), EMAIL])
    password = PasswordField(
        "Password",
        validators=[InputRequired(), Length(min=8, max=1024, message="Use at least 8 characters.")],
    )
    confirm = PasswordField(
        "Confirm password",
        validators=[InputRequired(), EqualTo("password", message="The passwords do not match.")],
    )


class ForgotPasswordForm(FlaskForm):
    email = StringField("Email", filters=[lower], validators=[InputRequired(), Length(max=254), EMAIL])


class ResetPasswordForm(FlaskForm):
    password = PasswordField(
        "New password",
        validators=[InputRequired(), Length(min=8, max=1024, message="Use at least 8 characters.")],
    )
    confirm = PasswordField(
        "Confirm password",
        validators=[InputRequired(), EqualTo("password", message="The passwords do not match.")],
    )


class ActionForm(FlaskForm):
    """Only the CSRF token, for buttons that change state (sign out, approve, reject)."""


class LogoutForm(ActionForm):
    """Signing out is a POST."""


class UserCreateForm(RegisterForm):
    role = SelectField("Role", choices=ROLES, default="staff", validators=[InputRequired()])
    # An administrator may set any password, of any length; self sign-up keeps its 8-character minimum.
    password = PasswordField("Password", validators=[InputRequired(), Length(max=1024)])


class UserEditForm(FlaskForm):
    email = StringField("Email", filters=[lower], validators=[Optional(), Length(max=254), EMAIL])
    role = SelectField("Role", choices=ROLES, validators=[InputRequired()])
    active = BooleanField("Active")
    password = PasswordField("New password (optional)", validators=[Optional(), Length(max=1024)])
    datasets = SelectMultipleField("Dataset access", coerce=int, choices=[])


class UserDeleteForm(FlaskForm):
    confirmation = BooleanField(
        "Confirm account deletion",
        false_values=(False, "false", "", "0"),
        validators=[DataRequired(message="Confirm account deletion.")],
    )


SCHEDULE_TASKS = [
    ("rule", "Rule detector"),
    ("isolation_forest", "Isolation Forest"),
    ("import", "Import the next BGL lines"),
]
SCHEDULE_INTERVALS = [
    (15, "Every 15 minutes"),
    (60, "Every hour"),
    (360, "Every 6 hours"),
    (1440, "Every day"),
]


class ScheduleForm(FlaskForm):
    """Create or edit a recurring job (Analysis > Schedules)."""

    name = StringField(
        "Schedule name",
        filters=[clean_label],
        validators=[InputRequired(), Length(min=1, max=100), valid_text],
    )
    task = SelectField("Task", choices=SCHEDULE_TASKS, default="rule", validators=[InputRequired()])
    interval_minutes = SelectField(
        "Runs", choices=SCHEDULE_INTERVALS, default=60, coerce=int, validators=[InputRequired()]
    )
    # Checked in validate_import_lines: an Optional() validator would stop the chain on an empty field.
    import_lines = IntegerField("Lines per import", default=10_000)
    enabled = BooleanField("Enabled", default=True)

    def validate_import_lines(self, field):
        if self.task.data != "import":
            return
        if field.data is None:
            raise ValidationError("Choose how many lines each import reads.")
        if not 100 <= field.data <= 100_000:
            raise ValidationError("Choose 100 to 100,000 lines.")
