import { useCallback, useEffect, useRef } from 'react';

/** Spread onto a tab's wrapper: nothing in it goes on playing, or starts, while the tab is not on screen. */
const useSilentWhileHidden = (isActive) => {
  const ref = useRef(null);
  useEffect(() => {
    if (!isActive) ref.current?.querySelectorAll('video, audio').forEach((media) => media.pause());
  }, [isActive]);
  // A file asked for just before leaving starts to play once it arrives.
  const onPlay = useCallback((event) => { if (!isActive) event.target.pause(); }, [isActive]);

  return { ref, onPlay };
};

export default useSilentWhileHidden;
