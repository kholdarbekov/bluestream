(function () {
    // The one navigation seam: tests replace it, the page leaves for Telegram through it.
    window.TelegramLinkCard = {
        navigate: function (url) {
            window.location.href = url;
        },
    };

    // The backend mints the one-time link; the page only navigates to what it answers.
    async function connectTelegram(event) {
        var button = event.currentTarget;
        var card = button.closest('#telegram-link-card');
        var failed = card.dataset.failedText;
        button.disabled = true;
        button.setAttribute('aria-busy', 'true');
        try {
            var response = await apiRequest('/auth/telegram-link?lang=' + encodeURIComponent(card.dataset.language), { method: 'POST' });
            var result = await response.json();
            if (response.ok && result.success) {
                window.TelegramLinkCard.navigate(result.data.telegram_link);
            } else {
                showNotification(result.message || failed, 'error');
            }
        } catch (error) {
            showNotification(failed, 'error');
        } finally {
            button.disabled = false;
            button.removeAttribute('aria-busy');
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('[data-action="connect-telegram"]').forEach(function (btn) {
            btn.addEventListener('click', connectTelegram);
        });
    });
})();
