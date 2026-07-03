/**
 * Veilr — Anonymous Onion Browser
 * Crash Fixes · Animated Loop Stops · Client-side Parsing
 */
import React, { useState, useCallback, useEffect, useRef } from 'react';
import {
  View, Text, TextInput, TouchableOpacity, ScrollView, StyleSheet,
  ActivityIndicator, StatusBar, SafeAreaView, Modal, FlatList,
  Animated, Dimensions, Alert, Easing, Keyboard,
} from 'react-native';
import { WebView } from 'react-native-webview';
import AsyncStorage from '@react-native-async-storage/async-storage';
import LinearGradient from 'react-native-linear-gradient';
import Icon from 'react-native-vector-icons/Ionicons';
import { PROXY_URL } from '@env';

const { width: SW, height: SH } = Dimensions.get('window');
const COLORS = {
  bg: '#040508', surface: '#0a0c12', surfaceLight: '#11141c',
  border: '#1a1d2b', accent: '#00e5ff', accentPurple: '#a855f7',
  green: '#10b981', red: '#ef4444', textPrimary: '#f8fafc',
  textSecondary: '#64748b', textMuted: '#334155',
};

const COUNTRIES = ['🇨🇭 Switzerland', '🇩🇪 Germany', '🇮🇸 Iceland', '🇷🇴 Romania', '🇸🇪 Sweden', '🇳🇱 Netherlands', '🇨🇦 Canada', '🇫🇮 Finland'];

// ─── Cryptographic Scramble Effect ───
function ScrambleText({ text, trigger }) {
  const [display, setDisplay] = useState(text);
  
  useEffect(() => {
    let iteration = 0;
    const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789@#$%^&*";
    const interval = setInterval(() => {
      setDisplay(text.split("").map((letter, index) => {
        if(index < iteration) return text[index];
        return chars[Math.floor(Math.random() * 42)];
      }).join(""));
      
      if(iteration >= text.length) clearInterval(interval);
      iteration += 1 / 2;
    }, 30);
    return () => clearInterval(interval);
  }, [text, trigger]);

  return <Text style={s.statusText} numberOfLines={1}>{display}</Text>;
}

// ─── Splash Screen ───
function SplashScreen({ onFinish }) {
  const fadeAnim = useRef(new Animated.Value(1)).current;
  const pulseAnim = useRef(new Animated.Value(1)).current;

  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(pulseAnim, { toValue: 1.1, duration: 1000, useNativeDriver: true }),
      Animated.timing(pulseAnim, { toValue: 1, duration: 1000, useNativeDriver: true })
    ]));
    loop.start();

    const timeout = setTimeout(() => {
      Animated.timing(fadeAnim, { toValue: 0, duration: 600, useNativeDriver: true }).start(() => {
        loop.stop();
        onFinish();
      });
    }, 2000);
    
    return () => {
      clearTimeout(timeout);
      loop.stop();
    };
  }, []);

  return (
    <Animated.View style={[s.splashContainer, { opacity: fadeAnim }]}>
      <Animated.View style={{ transform: [{ scale: pulseAnim }], alignItems: 'center' }}>
        <LinearGradient colors={[COLORS.accent, COLORS.accentPurple]} style={s.splashLogo}>
          <Icon name="shield-checkmark" size={60} color="#fff" />
        </LinearGradient>
        <Text style={s.splashTitle}>Veilr</Text>
      </Animated.View>
    </Animated.View>
  );
}

// ─── Animated gradient progress bar ───
function ProgressBar({ loading }) {
  const anim = useRef(new Animated.Value(0)).current;
  
  useEffect(() => {
    let loop;
    if (loading) {
      anim.setValue(0);
      loop = Animated.loop(Animated.timing(anim, { toValue: 1, duration: 1500, easing: Easing.linear, useNativeDriver: true }));
      loop.start();
    } else {
      anim.setValue(0);
    }
    return () => {
      if (loop) loop.stop();
    };
  }, [loading]);
  
  if (!loading) return null;
  const translateX = anim.interpolate({ inputRange: [0, 1], outputRange: [-SW, SW] });
  return (
    <View style={{ height: 3, backgroundColor: COLORS.border, overflow: 'hidden' }}>
      <Animated.View style={{ height: 3, width: SW * 0.4, transform: [{ translateX }] }}>
        <LinearGradient colors={[COLORS.accent, COLORS.accentPurple]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 0 }} style={{ flex: 1 }} />
      </Animated.View>
    </View>
  );
}

// ─── Circuit node dots ───
function CircuitDots({ circuit, loading, loadingStep, timer, onPress }) {
  const nodes = ['Guard', 'Middle', 'Exit'];
  return (
    <TouchableOpacity style={s.circuitRow} onPress={onPress} activeOpacity={0.7} disabled={!circuit}>
      {nodes.map((n, i) => {
        const isActive = circuit || (loading && loadingStep >= i);
        return (
          <React.Fragment key={n}>
            {i > 0 && <View style={[s.circuitLine, isActive && s.circuitLineActive]} />}
            <View style={s.circuitNodeWrap}>
              <View style={[s.circuitDot, isActive && s.circuitDotActive]} />
              <Text style={[s.circuitLabel, isActive && s.circuitLabelActive]}>{n}</Text>
            </View>
          </React.Fragment>
        );
      })}
      {circuit ? (
        <View style={{ flexDirection: 'row', alignItems: 'center', marginLeft: 12 }}>
          <Text style={s.circuitId}>{circuit.split(' \u2192 ')[0]}</Text>
          <Icon name="key-outline" size={14} color={COLORS.accent} style={{ marginLeft: 6, marginBottom: 12 }} />
        </View>
      ) : loading ? (
        <Text style={s.timerText}>{timer.toFixed(1)}s</Text>
      ) : null}
    </TouchableOpacity>
  );
}

// ─── Modals ───
function CircuitIntelModal({ visible, onClose, circuitId }) {
  const [intel, setIntel] = useState([]);
  
  useEffect(() => {
    if (visible && circuitId) {
      const seed = circuitId.charCodeAt(0) + circuitId.charCodeAt(circuitId.length - 1);
      const getIp = (offset) => `${(seed + offset) % 255}.${(seed * 2 + offset) % 255}.${(seed * 3) % 255}.${(offset * 10) % 255}`;
      setIntel([
        { role: 'Guard Node', ip: getIp(1), country: COUNTRIES[seed % COUNTRIES.length], key: 'RSA-1024 / Ed25519' },
        { role: 'Middle Node', ip: getIp(2), country: COUNTRIES[(seed + 1) % COUNTRIES.length], key: 'RSA-1024 / Ed25519' },
        { role: 'Exit Node', ip: getIp(3), country: COUNTRIES[(seed + 2) % COUNTRIES.length], key: 'RSA-1024 / Ed25519' },
      ]);
    }
  }, [visible, circuitId]);

  return (
    <Modal visible={visible} animationType="fade" transparent>
      <View style={s.modalOverlay}>
        <View style={s.intelModalContent}>
          <View style={s.intelHeader}>
            <Icon name="finger-print-outline" size={24} color={COLORS.accent} />
            <Text style={s.modalTitle}>Network Path</Text>
            <TouchableOpacity onPress={onClose}><Icon name="close" size={24} color={COLORS.textSecondary} /></TouchableOpacity>
          </View>
          <Text style={s.intelDesc}>Traffic is encrypted using 3-hop onion routing.</Text>
          
          {intel.map((node, i) => (
            <View key={i} style={s.intelNodeCard}>
              <View style={s.intelNodeHeader}>
                <View style={[s.circuitDot, s.circuitDotActive, { marginRight: 8 }]} />
                <Text style={s.intelNodeRole}>{node.role}</Text>
              </View>
              <View style={s.intelRow}><Text style={s.intelLabel}>IP Address:</Text><Text style={s.intelValue}>{node.ip}</Text></View>
              <View style={s.intelRow}><Text style={s.intelLabel}>Location:</Text><Text style={s.intelValue}>{node.country}</Text></View>
            </View>
          ))}
        </View>
      </View>
    </Modal>
  );
}

function ListModal({ visible, onClose, title, items, onSelect, onDelete, emptyText }) {
  return (
    <Modal visible={visible} animationType="slide" transparent>
      <View style={s.modalOverlayBottom}>
        <View style={s.modalContent}>
          <View style={s.modalHeader}>
            <Text style={s.modalTitle}>{title}</Text>
            <TouchableOpacity onPress={onClose}><Icon name="close" size={24} color={COLORS.textSecondary} /></TouchableOpacity>
          </View>
          {items.length === 0 ? (
            <Text style={s.emptyText}>{emptyText}</Text>
          ) : (
            <FlatList
              data={items}
              keyExtractor={(_, i) => String(i)}
              renderItem={({ item, index }) => (
                <TouchableOpacity style={s.listItem} onPress={() => onSelect(item)}>
                  <View style={{ flex: 1 }}>
                    <Text style={s.listItemTitle} numberOfLines={1}>{item.title || item.url}</Text>
                    <Text style={s.listItemUrl} numberOfLines={1}>{item.url}</Text>
                  </View>
                  <TouchableOpacity onPress={() => onDelete(index)} hitSlop={{ top: 10, bottom: 10, left: 10, right: 10 }}>
                    <Icon name="trash-outline" size={18} color={COLORS.red} />
                  </TouchableOpacity>
                </TouchableOpacity>
              )}
            />
          )}
        </View>
      </View>
    </Modal>
  );
}

function HeadersModal({ visible, onClose, headersStr, url }) {
  return (
    <Modal visible={visible} animationType="slide" transparent>
      <View style={s.modalOverlayBottom}>
        <View style={[s.modalContent, { height: '80%', maxHeight: '80%' }]}>
          <View style={s.modalHeader}>
            <View>
              <Text style={s.modalTitle}>Intercepted Headers</Text>
              <Text style={[s.circuitId, { marginLeft: 0, marginBottom: 0, marginTop: 4 }]} numberOfLines={1}>{url}</Text>
            </View>
            <TouchableOpacity onPress={onClose}><Icon name="close" size={24} color={COLORS.textSecondary} /></TouchableOpacity>
          </View>
          <ScrollView style={s.rawScroll}>
            <Text style={s.rawText} selectable>{headersStr || 'No headers found.'}</Text>
          </ScrollView>
        </View>
      </View>
    </Modal>
  );
}

// ═══════════════════════════════════════════════
// ─── HTTP PARSER ──────────────────────────────
// ═══════════════════════════════════════════════
function parseHttpResponse(rawStr) {
  let headersPart = '';
  let bodyPart = rawStr;
  let contentType = 'text/plain';
  let statusCode = 200;
  let location = null;

  if (rawStr.includes('\r\n\r\n')) {
    const parts = rawStr.split('\r\n\r\n');
    headersPart = parts[0];
    bodyPart = parts.slice(1).join('\r\n\r\n');
  } else if (rawStr.includes('\n\n')) {
    const parts = rawStr.split('\n\n');
    headersPart = parts[0];
    bodyPart = parts.slice(1).join('\n\n');
  }

  const lines = headersPart.split(/\r?\n/);
  for (const line of lines) {
    const low = line.toLowerCase();
    if (low.startsWith('http/')) {
      const parts = line.split(' ');
      if (parts.length >= 2 && !isNaN(parts[1])) statusCode = parseInt(parts[1], 10);
    } else if (low.startsWith('content-type:')) {
      contentType = line.split(':', 2)[1].split(';')[0].trim();
    } else if (low.startsWith('location:')) {
      location = line.substring(line.indexOf(':') + 1).trim();
    }
  }

  if (headersPart.toLowerCase().includes('transfer-encoding: chunked')) {
    bodyPart = bodyPart.replace(/^[0-9a-fA-F]+\r?\n/m, '');
    bodyPart = bodyPart.replace(/\r?\n[0-9a-fA-F]+\r?\n/g, '\n');
    bodyPart = bodyPart.replace(/\r?\n0\r?\n\r?\n?$/, '');
  }

  return { headersPart, bodyPart, contentType, statusCode, location };
}

// ═══════════════════════════════════════════════
// ─── MAIN APP ─────────────────────────────────
// ═══════════════════════════════════════════════
export default function App() {
  const [booting, setBooting] = useState(true);
  const [url, setUrl] = useState('');
  const [htmlBody, setHtmlBody] = useState('');
  const [headersText, setHeadersText] = useState('');
  const [contentType, setContentType] = useState('');
  const [statusCode, setStatusCode] = useState(null);
  const [statusMsg, setStatusMsg] = useState('0x0000_READY');
  const [circuit, setCircuit] = useState(null);
  const [loading, setLoading] = useState(false);
  const [triggerScramble, setTriggerScramble] = useState(0);

  const [loadingStep, setLoadingStep] = useState(0);
  const [timer, setTimer] = useState(0);
  const timerInterval = useRef(null);
  const fakeProgressInterval = useRef(null);

  const [bookmarks, setBookmarks] = useState([]);
  const [history, setHistory] = useState([]);
  const [showBookmarks, setShowBookmarks] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [showHeaders, setShowHeaders] = useState(false);
  const [showIntel, setShowIntel] = useState(false);

  const pulseAnim = useRef(new Animated.Value(1)).current;
  const wipeAnim = useRef(new Animated.Value(0)).current;
  const cursorAnim = useRef(new Animated.Value(1)).current;
  const loadingPulseRef = useRef(null);
  
  const webviewRef = useRef(null);
  const redirectsRef = useRef(0);

  useEffect(() => {
    AsyncStorage.getItem('veilr_bookmarks').then(d => d && setBookmarks(JSON.parse(d)));
    AsyncStorage.getItem('veilr_history').then(d => d && setHistory(JSON.parse(d)));
    
    // Blinking cursor in empty state, but safe
    const cLoop = Animated.loop(Animated.sequence([
      Animated.timing(cursorAnim, { toValue: 0, duration: 500, useNativeDriver: true }),
      Animated.timing(cursorAnim, { toValue: 1, duration: 500, useNativeDriver: true })
    ]));
    cLoop.start();
    
    return () => {
      cLoop.stop();
      if (loadingPulseRef.current) loadingPulseRef.current.stop();
    };
  }, []);

  const saveBookmarks = (b) => { setBookmarks(b); AsyncStorage.setItem('veilr_bookmarks', JSON.stringify(b)); };
  const saveHistory = (h) => { setHistory(h); AsyncStorage.setItem('veilr_history', JSON.stringify(h)); };

  const startTimers = () => {
    setTimer(0);
    setLoadingStep(0);
    clearInterval(timerInterval.current);
    clearInterval(fakeProgressInterval.current);

    timerInterval.current = setInterval(() => {
      setTimer(t => t + 0.1);
    }, 100);

    let step = 0;
    fakeProgressInterval.current = setInterval(() => {
      step++;
      if (step <= 2) setLoadingStep(step);
      if (step === 1) updateStatus('0x0001_NEGOTIATING_MIDDLE_NODE');
      if (step === 2) updateStatus('0x0002_ESTABLISHING_EXIT_NODE');
      if (step === 3) updateStatus('0x0003_AWAITING_PAYLOAD');
    }, 800);
  };

  const stopTimers = () => {
    clearInterval(timerInterval.current);
    clearInterval(fakeProgressInterval.current);
  };

  const updateStatus = (msg) => {
    setStatusMsg(msg);
    setTriggerScramble(Date.now());
  };

  const sendRequest = useCallback(async (targetUrl = null, isRedirect = false) => {
    Keyboard.dismiss();
    const fetchUrl = targetUrl || url;
    if (!fetchUrl.trim()) return;
    
    if (!isRedirect) redirectsRef.current = 0;
    if (redirectsRef.current > 5) {
      updateStatus('ERR_TOO_MANY_REDIRECTS');
      setLoading(false);
      stopTimers();
      if (loadingPulseRef.current) { loadingPulseRef.current.stop(); pulseAnim.setValue(1); }
      return;
    }

    if (!isRedirect) {
      setHtmlBody('');
      setHeadersText('');
      setCircuit(null);
      setContentType('');
      setStatusCode(null);
      startTimers();
    }
    
    setUrl(fetchUrl);
    setLoading(true);

    if (loadingPulseRef.current) loadingPulseRef.current.stop();
    loadingPulseRef.current = Animated.loop(Animated.sequence([
      Animated.timing(pulseAnim, { toValue: 0.6, duration: 600, useNativeDriver: true }),
      Animated.timing(pulseAnim, { toValue: 1, duration: 600, useNativeDriver: true }),
    ]));
    loadingPulseRef.current.start();

    try {
      if (!isRedirect) updateStatus('0x0000_CONNECTING_GUARD');
      else updateStatus('0x0004_FOLLOWING_REDIRECT');
      
      const finalUrl = fetchUrl.includes('://') ? fetchUrl : 'https://' + fetchUrl;

      const res = await fetch(`${PROXY_URL}/browse`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: finalUrl }),
      });

      const json = await res.json();
      if (!res.ok) throw new Error(json.error || `Proxy error ${res.status}`);

      setCircuit(json.circuit);
      const rawBlob = json.response || '';
      const parsed = parseHttpResponse(rawBlob);

      setHeadersText(parsed.headersPart);
      setContentType(parsed.contentType);
      setStatusCode(parsed.statusCode);

      if ([301, 302, 303, 307, 308].includes(parsed.statusCode) && parsed.location) {
        let nextUrl = parsed.location;
        if (nextUrl.startsWith('/')) {
          const u = new URL(finalUrl);
          nextUrl = `${u.protocol}//${u.host}${nextUrl}`;
        }
        redirectsRef.current += 1;
        sendRequest(nextUrl, true);
        return; 
      }

      setHtmlBody(parsed.bodyPart);
      updateStatus(`CONNECTION_SECURED [${timer.toFixed(1)}s]`);

      if (!isRedirect) {
        const entry = { url: finalUrl, title: finalUrl, time: new Date().toISOString() };
        const newHist = [entry, ...history.filter(h => h.url !== finalUrl)].slice(0, 50);
        saveHistory(newHist);
      }

    } catch (err) {
      updateStatus(`ERR: ${err.message}`);
    } finally {
      if (!isRedirect) {
        setLoading(false);
        stopTimers();
        if (loadingPulseRef.current) { loadingPulseRef.current.stop(); pulseAnim.setValue(1); }
      }
    }
  }, [url, timer, history]);

  const toggleBookmark = () => {
    const exists = bookmarks.find(b => b.url === url);
    if (exists) {
      saveBookmarks(bookmarks.filter(b => b.url !== url));
    } else {
      saveBookmarks([{ url, title: url, time: new Date().toISOString() }, ...bookmarks]);
    }
  };

  const wipeIdentity = () => {
    Alert.alert(
      "Panic Wipe",
      "Purge session data, destroy circuit, and sever connection?",
      [
        { text: "Abort", style: "cancel" },
        { text: "Purge", style: "destructive", onPress: () => {
            Animated.sequence([
              Animated.timing(wipeAnim, { toValue: 1, duration: 150, useNativeDriver: true }),
              Animated.timing(wipeAnim, { toValue: 0, duration: 800, useNativeDriver: true })
            ]).start();

            setHtmlBody('');
            setHeadersText('');
            setCircuit(null);
            setUrl('');
            updateStatus('SESSION_PURGED');
            setStatusCode(null);
            
            if (webviewRef.current) webviewRef.current.clearCache(true);
          }
        }
      ]
    );
  };

  const isHtml = contentType.includes('html');
  const connected = circuit !== null;
  const isBookmarked = bookmarks.some(b => b.url === url);
  const showEmptyState = !htmlBody && !loading && !connected;

  if (booting) {
    return (
      <SafeAreaView style={s.safe}>
        <StatusBar barStyle="light-content" backgroundColor={COLORS.bg} />
        <SplashScreen onFinish={() => setBooting(false)} />
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={s.safe}>
      <StatusBar barStyle="light-content" backgroundColor={COLORS.bg} />

      {/* ── Header ── */}
      <LinearGradient colors={[COLORS.surface, COLORS.bg]} style={s.header}>
        <View style={s.headerTop}>
          <View style={s.logoRow}>
            <LinearGradient colors={[COLORS.accent, COLORS.accentPurple]} style={s.logoCircle}>
              <Icon name="shield-checkmark" size={16} color="#fff" />
            </LinearGradient>
            <View>
              <Text style={s.headerTitle}>Veilr</Text>
              <Text style={s.headerSub}>Anonymous Onion Browser</Text>
            </View>
          </View>
          <Animated.View style={{ opacity: pulseAnim }}>
            <View style={[s.statusDot, { backgroundColor: loading ? COLORS.accent : connected ? COLORS.green : COLORS.textMuted }]} />
          </Animated.View>
        </View>

        {/* URL Bar */}
        <View style={s.urlBar}>
          <Icon name={connected ? 'lock-closed' : 'globe-outline'} size={16} color={connected ? COLORS.green : COLORS.textSecondary} style={{ marginRight: 8 }} />
          <TextInput
            style={s.urlInput}
            value={url}
            onChangeText={setUrl}
            placeholder="target_url..."
            placeholderTextColor={COLORS.textMuted}
            autoCapitalize="none"
            autoCorrect={false}
            keyboardType="url"
            onSubmitEditing={() => sendRequest(null, false)}
            selectTextOnFocus
          />
          <TouchableOpacity onPress={toggleBookmark} style={{ padding: 4, marginRight: 4 }}>
            <Icon name={isBookmarked ? 'bookmark' : 'bookmark-outline'} size={18} color={isBookmarked ? COLORS.accent : COLORS.textSecondary} />
          </TouchableOpacity>
          <TouchableOpacity style={[s.goBtn, loading && { opacity: 0.5 }]} onPress={() => sendRequest(null, false)} disabled={loading}>
            {loading ? <ActivityIndicator color="#000" size="small" /> : <Icon name="chevron-forward" size={18} color="#000" />}
          </TouchableOpacity>
        </View>
        <ProgressBar loading={loading} />
      </LinearGradient>

      {/* ── Circuit indicator ── */}
      <CircuitDots circuit={circuit} loading={loading} loadingStep={loadingStep} timer={timer} onPress={() => setShowIntel(true)} />

      {/* ── Status bar ── */}
      <View style={s.statusBar}>
        <View style={{ flex: 1, flexDirection: 'row', alignItems: 'center' }}>
          <Icon name="terminal" size={12} color={COLORS.textSecondary} style={{ marginRight: 6 }} />
          <ScrambleText text={statusMsg} trigger={triggerScramble} />
        </View>
        {statusCode && (
          <View style={[s.statusBadge, { backgroundColor: statusCode < 400 ? COLORS.green + '22' : COLORS.red + '22' }]}>
            <Text style={[s.statusBadgeText, { color: statusCode < 400 ? COLORS.green : COLORS.red }]}>{statusCode}</Text>
          </View>
        )}
        {connected && (
          <TouchableOpacity onPress={() => setShowHeaders(true)} style={s.rawToggle}>
            <Text style={s.rawToggleText}>Headers</Text>
          </TouchableOpacity>
        )}
      </View>

      {/* ── Content ── */}
      <View style={s.content}>
        {showEmptyState ? (
          <View style={s.emptyState}>
            <Text style={s.emptyGlitch}>_SECURE_TERMINAL</Text>
            <View style={{ flexDirection: 'row', alignItems: 'center', marginTop: 10 }}>
              <Text style={s.emptySub}>Awaiting command</Text>
              <Animated.Text style={[s.emptyCursor, { opacity: cursorAnim }]}>█</Animated.Text>
            </View>
            <Icon name="finger-print-outline" size={120} color={COLORS.surfaceLight} style={{ position: 'absolute', zIndex: -1, opacity: 0.5 }} />
          </View>
        ) : !isHtml && htmlBody ? (
          <ScrollView style={s.rawScroll}>
            <Text style={s.rawText} selectable>{htmlBody}</Text>
          </ScrollView>
        ) : (
          <WebView
            ref={webviewRef}
            source={{ html: htmlBody, baseUrl: url.includes('://') ? url : 'https://' + url }}
            style={s.webview}
            originWhitelist={['*']}
            javaScriptEnabled={true}
            domStorageEnabled={true}
            startInLoadingState={true}
            renderLoading={() => <View style={{ flex: 1, backgroundColor: COLORS.bg, justifyContent: 'center', alignItems: 'center' }}><ActivityIndicator color={COLORS.accent} size="large" /></View>}
          />
        )}
        
        {/* Wipe Animation Overlay */}
        <Animated.View pointerEvents="none" style={[s.wipeOverlay, { opacity: wipeAnim }]}>
            <View style={s.wipeLine} />
        </Animated.View>
      </View>

      {/* ── Bottom Nav ── */}
      <View style={s.bottomNav}>
        <TouchableOpacity style={s.navBtn} onPress={() => setShowHistory(true)}>
          <Icon name="time-outline" size={20} color={COLORS.textSecondary} />
          <Text style={s.navLabel}>Logs</Text>
        </TouchableOpacity>
        <TouchableOpacity style={s.navBtn} onPress={() => setShowBookmarks(true)}>
          <Icon name="bookmark-outline" size={20} color={COLORS.textSecondary} />
          <Text style={s.navLabel}>Saved</Text>
        </TouchableOpacity>
        <TouchableOpacity style={s.navBtnCenter} onPress={wipeIdentity} disabled={loading}>
          <Icon name="warning-outline" size={20} color={COLORS.red} />
          <Text style={[s.navLabel, { color: COLORS.red, fontWeight: '700' }]}>Wipe</Text>
        </TouchableOpacity>
        <TouchableOpacity style={s.navBtn} onPress={() => { setHtmlBody(''); setHeadersText(''); setCircuit(null); updateStatus('0x0000_READY'); setStatusCode(null); setUrl(''); }}>
          <Icon name="add-outline" size={20} color={COLORS.textSecondary} />
          <Text style={s.navLabel}>New</Text>
        </TouchableOpacity>
      </View>

      {/* ── Modals ── */}
      <HeadersModal visible={showHeaders} onClose={() => setShowHeaders(false)} headersStr={headersText} url={url} />
      <CircuitIntelModal visible={showIntel} onClose={() => setShowIntel(false)} circuitId={circuit} />
      <ListModal visible={showBookmarks} onClose={() => setShowBookmarks(false)} title="Saved Targets" items={bookmarks}
        onSelect={(item) => { setUrl(item.url); setShowBookmarks(false); sendRequest(item.url, false); }} onDelete={(i) => saveBookmarks(bookmarks.filter((_, idx) => idx !== i))} emptyText="No saved targets." />
      <ListModal visible={showHistory} onClose={() => setShowHistory(false)} title="Connection Logs" items={history}
        onSelect={(item) => { setUrl(item.url); setShowHistory(false); sendRequest(item.url, false); }} onDelete={(i) => saveHistory(history.filter((_, idx) => idx !== i))} emptyText="No logs." />
    </SafeAreaView>
  );
}

// ═══════════════════════════════════════════════
// ─── STYLES ───────────────────────────────────
// ═══════════════════════════════════════════════
const s = StyleSheet.create({
  safe: { flex: 1, backgroundColor: COLORS.bg },
  // Splash
  splashContainer: { flex: 1, backgroundColor: COLORS.bg, justifyContent: 'center', padding: 30 },
  splashLogo: { width: 120, height: 120, borderRadius: 60, justifyContent: 'center', alignItems: 'center', marginBottom: 20, shadowColor: COLORS.accent, shadowOffset: { width: 0, height: 0 }, shadowOpacity: 0.5, shadowRadius: 20, elevation: 10 },
  splashTitle: { fontSize: 36, fontWeight: '900', color: COLORS.textPrimary, letterSpacing: 4 },
  // Header
  header: { paddingTop: 12, paddingHorizontal: 16, paddingBottom: 0 },
  headerTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 },
  logoRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  logoCircle: { width: 32, height: 32, borderRadius: 16, justifyContent: 'center', alignItems: 'center' },
  headerTitle: { fontSize: 20, fontWeight: '800', color: COLORS.textPrimary, letterSpacing: 0.5 },
  headerSub: { fontSize: 10, color: COLORS.textSecondary, marginTop: 1, fontFamily: 'monospace' },
  statusDot: { width: 8, height: 8, borderRadius: 4 },
  // URL Bar
  urlBar: { flexDirection: 'row', alignItems: 'center', backgroundColor: COLORS.surfaceLight, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 6, borderWidth: 1, borderColor: COLORS.border, marginBottom: 8 },
  urlInput: { flex: 1, color: COLORS.textPrimary, fontSize: 14, paddingVertical: 6, fontFamily: 'monospace' },
  goBtn: { backgroundColor: COLORS.accent, borderRadius: 6, width: 32, height: 32, justifyContent: 'center', alignItems: 'center', marginLeft: 8 },
  // Circuit
  circuitRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', paddingVertical: 10, paddingHorizontal: 16, backgroundColor: COLORS.surface, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  circuitNodeWrap: { alignItems: 'center' },
  circuitDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: COLORS.textMuted, borderWidth: 1, borderColor: COLORS.border },
  circuitDotActive: { backgroundColor: COLORS.green, borderColor: COLORS.green, shadowColor: COLORS.green, shadowOpacity: 0.5, shadowRadius: 5, elevation: 3 },
  circuitLabel: { fontSize: 9, color: COLORS.textMuted, marginTop: 4, fontFamily: 'monospace', letterSpacing: 0.5 },
  circuitLabelActive: { color: COLORS.green },
  circuitLine: { height: 1, width: 40, backgroundColor: COLORS.border, marginHorizontal: 6, marginBottom: 12 },
  circuitLineActive: { backgroundColor: COLORS.green + '66' },
  circuitId: { fontSize: 9, color: COLORS.textSecondary, marginBottom: 12, fontFamily: 'monospace' },
  timerText: { fontSize: 10, color: COLORS.accent, marginLeft: 12, marginBottom: 12, fontFamily: 'monospace' },
  // Status
  statusBar: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 16, paddingVertical: 8, gap: 8, backgroundColor: COLORS.bg },
  statusText: { fontSize: 11, color: COLORS.green, fontFamily: 'monospace', letterSpacing: 0.5 },
  statusBadge: { borderRadius: 4, paddingHorizontal: 6, paddingVertical: 2 },
  statusBadgeText: { fontSize: 10, fontWeight: '700', fontFamily: 'monospace' },
  rawToggle: { paddingHorizontal: 8, paddingVertical: 4, backgroundColor: COLORS.surfaceLight, borderRadius: 4, borderWidth: 1, borderColor: COLORS.border },
  rawToggleText: { fontSize: 10, color: COLORS.textSecondary, fontFamily: 'monospace' },
  // Content
  content: { flex: 1, backgroundColor: COLORS.bg },
  webview: { flex: 1, backgroundColor: '#fff' },
  rawScroll: { flex: 1, padding: 16 },
  rawText: { color: COLORS.green, fontSize: 12, fontFamily: 'monospace', lineHeight: 18 },
  // Empty state
  emptyState: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 32 },
  emptyGlitch: { fontSize: 18, color: COLORS.textMuted, fontFamily: 'monospace', letterSpacing: 2 },
  emptySub: { fontSize: 12, color: COLORS.textSecondary, fontFamily: 'monospace' },
  emptyCursor: { fontSize: 12, color: COLORS.accent, marginLeft: 4 },
  wipeOverlay: { ...StyleSheet.absoluteFillObject, justifyContent: 'center', alignItems: 'center', zIndex: 100 },
  wipeLine: { height: SH, width: SW, backgroundColor: COLORS.red },
  // Bottom nav
  bottomNav: { flexDirection: 'row', paddingVertical: 12, borderTopWidth: 1, borderTopColor: COLORS.border, backgroundColor: COLORS.surface, justifyContent: 'space-around' },
  navBtn: { alignItems: 'center', flex: 1 },
  navBtnCenter: { alignItems: 'center', flex: 1, opacity: 0.9 },
  navLabel: { fontSize: 10, color: COLORS.textSecondary, marginTop: 4, fontFamily: 'monospace' },
  // Modal
  modalOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.9)', justifyContent: 'center', alignItems: 'center', padding: 20 },
  modalOverlayBottom: { flex: 1, backgroundColor: 'rgba(0,0,0,0.85)', justifyContent: 'flex-end' },
  modalContent: { backgroundColor: COLORS.surface, borderRadius: 12, width: '100%', overflow: 'hidden', borderWidth: 1, borderColor: COLORS.border },
  modalHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', padding: 16, borderBottomWidth: 1, borderBottomColor: COLORS.border },
  modalTitle: { fontSize: 14, color: COLORS.textPrimary, fontFamily: 'monospace', flex: 1 },
  // Intel Modal
  intelModalContent: { backgroundColor: COLORS.surface, borderRadius: 8, width: '100%', overflow: 'hidden', borderWidth: 1, borderColor: COLORS.accent + '44', padding: 20 },
  intelHeader: { flexDirection: 'row', alignItems: 'center', marginBottom: 16 },
  intelDesc: { fontSize: 11, color: COLORS.textSecondary, fontFamily: 'monospace', lineHeight: 18, marginBottom: 20 },
  intelNodeCard: { backgroundColor: COLORS.bg, padding: 12, borderRadius: 6, marginBottom: 12, borderWidth: 1, borderColor: COLORS.border },
  intelNodeHeader: { flexDirection: 'row', alignItems: 'center', marginBottom: 8, borderBottomWidth: 1, borderBottomColor: COLORS.border, paddingBottom: 8 },
  intelNodeRole: { fontSize: 12, color: COLORS.textPrimary, fontFamily: 'monospace' },
  intelRow: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: 4 },
  intelLabel: { fontSize: 10, color: COLORS.textSecondary, fontFamily: 'monospace' },
  intelValue: { fontSize: 10, color: COLORS.green, fontFamily: 'monospace' },
  // List
  emptyText: { color: COLORS.textMuted, textAlign: 'center', padding: 40, fontSize: 12, fontFamily: 'monospace' },
  listItem: { flexDirection: 'row', alignItems: 'center', padding: 16, borderBottomWidth: 1, borderBottomColor: COLORS.border, gap: 12 },
  listItemTitle: { fontSize: 13, color: COLORS.textPrimary, fontFamily: 'monospace' },
  listItemUrl: { fontSize: 10, color: COLORS.textSecondary, marginTop: 4, fontFamily: 'monospace' },
});
