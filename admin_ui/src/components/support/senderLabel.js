// The server's stand-in address for an email that named no sender.
const UNKNOWN_SENDER = 'unknown';

const senderLabel = (address, t) => (address === UNKNOWN_SENDER
  ? t('ui.support.unknown_sender', { defaultValue: 'Unknown sender' })
  : address);

export default senderLabel;
