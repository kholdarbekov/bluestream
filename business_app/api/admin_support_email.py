"""The admin Support Inbox's Email tab."""

import os

from flask import Blueprint, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from pydantic import ValidationError as PydanticValidationError
from werkzeug.wsgi import wrap_file

from business_app.serializers.email_inbox_serializers import EmailReplyForm, EmailSpamRequest
from business_app.utils.api_responses import success_response, validation_error_response
from business_app.utils.constants import MAX_DB_INT
from business_app.utils.decorators import validate_admin_action
from business_app.utils.exceptions import ValidationError
from business_app.utils.failure_logging import answers_failures
from business_app.utils.file_response import safe_file_response
from business_app.utils.rate_limiting import exempt_from_default_limit
from business_app.utils.service_factory import get_email_inbox_service

admin_support_email_bp = Blueprint("admin_support_email", __name__)


def _number_arg(name: str, default: int) -> int:
    try:
        return max(int(request.args.get(name, default)), 1)
    except ValueError:
        return default


def _page_args(default_per_page: int) -> dict:
    return {
        "page": min(_number_arg("page", 1), MAX_DB_INT),  # beyond it the offset overflows
        "per_page": min(_number_arg("per_page", default_per_page), 100),
    }


@admin_support_email_bp.route("/support/email/conversations", methods=["GET"])
@exempt_from_default_limit  # the admin UI polls it, as it does the Telegram tab's list
@jwt_required()
@validate_admin_action(["manage_support"])
@answers_failures
def list_email_conversations():
    """List email conversations (most recent first), or with spam=true the hidden senders."""
    # Passed straight on: a variable of this function would be reported with any failure, and a search is often a name.
    return success_response(
        data=get_email_inbox_service().list_conversations(
            # Without NUL characters, which Postgres refuses.
            search=request.args.get("search", "").replace("\x00", "").strip() or None,
            spam=(request.args.get("spam") or "").lower() == "true",
            **_page_args(20),
        )
    )


@admin_support_email_bp.route("/support/email/conversations/<int:conversation_id>/messages", methods=["GET"])
@exempt_from_default_limit  # the admin UI polls it, as it does the Telegram tab's thread
@jwt_required()
@validate_admin_action(["manage_support"])
@answers_failures
def get_email_thread(conversation_id):
    """One page of a conversation's messages: page 1 is the newest, each page oldest first."""
    return success_response(data=get_email_inbox_service().get_thread(conversation_id, **_page_args(50)))


@admin_support_email_bp.route("/support/email/conversations/<int:conversation_id>/read", methods=["POST"])
@jwt_required()
@validate_admin_action(["manage_support"])
@answers_failures
def mark_email_conversation_read(conversation_id):
    """Mark all incoming emails of a conversation as read."""
    return success_response(data={"marked_read": get_email_inbox_service().mark_read(conversation_id)})


@admin_support_email_bp.route("/support/email/conversations/<int:conversation_id>/reply", methods=["POST"])
@jwt_required()
@validate_admin_action(["manage_support"])
@answers_failures
def reply_to_email_conversation(conversation_id):
    """Answer one incoming email: multipart with content, reply_to_message_id, reply_key and files.

    A 200 means that the reply is saved; `delivery` says whether it was sent. The same reply_key again sends nothing and
    answers with the saved reply.
    """
    try:
        form = EmailReplyForm.model_validate(request.form.to_dict())
        return success_response(
            data=get_email_inbox_service().send_reply(
                conversation_id,
                int(get_jwt_identity()),
                content=form.content,
                reply_to_message_id=form.reply_to_message_id,
                reply_key=form.reply_key,
                files=[(file.filename or "", file.mimetype, file.read()) for file in request.files.getlist("files")],
            )
        )
    except PydanticValidationError as exc:
        return validation_error_response(exc.errors())
    except ValidationError as exc:
        return validation_error_response(str(exc))


@admin_support_email_bp.route("/support/email/conversations/<int:conversation_id>/spam", methods=["POST"])
@jwt_required()
@validate_admin_action(["manage_support"])
@answers_failures
def set_email_conversation_spam(conversation_id):
    """Hide a sender as spam, or bring them back."""
    try:
        payload = EmailSpamRequest.model_validate(request.get_json(silent=True))
    except PydanticValidationError as exc:
        return validation_error_response(str(exc))
    return success_response(data=get_email_inbox_service().set_spam(conversation_id, payload.is_spam))


@admin_support_email_bp.route("/support/email/attachments/<int:attachment_id>", methods=["GET"])
@jwt_required()
@validate_admin_action(["manage_support"])
@answers_failures
def get_email_attachment(attachment_id):
    """Stream one stored attachment. Takes an id only, never a path."""
    attachment, handle = get_email_inbox_service().open_attachment(attachment_id)
    response = safe_file_response(
        wrap_file(request.environ, handle),
        mime=attachment.mime_type,
        filename=attachment.file_name,
        content_length=os.fstat(handle.fileno()).st_size,
    )
    # Hands the wrapper itself to the server, which closes the file and can send it without reading it into memory.
    response.direct_passthrough = True
    return response
