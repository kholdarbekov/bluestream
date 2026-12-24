import { useCallback, useEffect, useRef } from 'react';

/**
 * For a reply box that may be off screen when its answer arrives (another chat, another tab, the page left):
 * `whenAway(person, text)` is the announcement naming whose box it was, or null while the box is on screen.
 */
const useWhenAway = (visible) => {
  const onScreen = useRef(visible);
  useEffect(() => {
    onScreen.current = visible;
    return () => { onScreen.current = false; };
  }, [visible]);

  return useCallback((person, text) => {
    if (onScreen.current) return null;
    return person ? `${person}: ${text}` : text;
  }, []);
};

export default useWhenAway;
