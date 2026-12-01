(function(){
  const iconAttrs='viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
  const I={
    x:'<path d="M18 6 6 18"></path><path d="m6 6 12 12"></path>',
    menu:'<path d="M4 6h16"></path><path d="M4 12h16"></path><path d="M4 18h16"></path>',
    home:'<path d="m3 10 9-7 9 7"></path><path d="M5 10v10h14V10"></path><path d="M9 20v-6h6v6"></path>',
    search:'<circle cx="11" cy="11" r="8"></circle><path d="m21 21-4.3-4.3"></path>',
    'search-check':'<circle cx="11" cy="11" r="8"></circle><path d="m21 21-4.3-4.3"></path><path d="m8 11 2 2 4-4"></path>',
    'file-search':'<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"></path><path d="M14 2v4a2 2 0 0 0 2 2h4"></path><circle cx="11" cy="15" r="3"></circle><path d="m13.5 17.5 2 2"></path>',
    plus:'<path d="M12 5v14"></path><path d="M5 12h14"></path>',
    'plus-circle':'<circle cx="12" cy="12" r="10"></circle><path d="M12 8v8"></path><path d="M8 12h8"></path>',
    check:'<path d="m20 6-11 11-5-5"></path>',
    'check-circle':'<circle cx="12" cy="12" r="10"></circle><path d="m9 12 2 2 4-4"></path>',
    'check-circle-2':'<circle cx="12" cy="12" r="10"></circle><path d="m9 12 2 2 4-4"></path>',
    'badge-check':'<path d="M3.85 8.62a4 4 0 0 1 4.78-4.77 4 4 0 0 1 6.74 0 4 4 0 0 1 4.78 4.78 4 4 0 0 1 0 6.74 4 4 0 0 1-4.78 4.78 4 4 0 0 1-6.74 0 4 4 0 0 1-4.78-4.78 4 4 0 0 1 0-6.75Z"></path><path d="m9 12 2 2 4-4"></path>',
    'badge-alert':'<path d="M3.85 8.62a4 4 0 0 1 4.78-4.77 4 4 0 0 1 6.74 0 4 4 0 0 1 4.78 4.78 4 4 0 0 1 0 6.74 4 4 0 0 1-4.78 4.78 4 4 0 0 1-6.74 0 4 4 0 0 1-4.78-4.78 4 4 0 0 1 0-6.75Z"></path><path d="M12 8v4"></path><path d="M12 16h.01"></path>',
    'badge-percent':'<path d="M3.85 8.62a4 4 0 0 1 4.78-4.77 4 4 0 0 1 6.74 0 4 4 0 0 1 4.78 4.78 4 4 0 0 1 0 6.74 4 4 0 0 1-4.78 4.78 4 4 0 0 1-6.74 0 4 4 0 0 1-4.78-4.78 4 4 0 0 1 0-6.75Z"></path><path d="m15 9-6 6"></path><path d="M9 9h.01"></path><path d="M15 15h.01"></path>',
    bell:'<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"></path><path d="M13.73 21a2 2 0 0 1-3.46 0"></path>',
    'bell-ring':'<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"></path><path d="M13.73 21a2 2 0 0 1-3.46 0"></path><path d="M2 8c0-2 1-4 2-5"></path><path d="M22 8c0-2-1-4-2-5"></path>',
    settings:'<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.38a2 2 0 0 0-.73-2.73l-.15-.09a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.73l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2Z"></path><circle cx="12" cy="12" r="3"></circle>',
    'settings-2':'<path d="M20 7h-9"></path><path d="M14 17H5"></path><circle cx="17" cy="17" r="3"></circle><circle cx="7" cy="7" r="3"></circle>',
    sliders:'<path d="M4 21v-7"></path><path d="M4 10V3"></path><path d="M12 21v-9"></path><path d="M12 8V3"></path><path d="M20 21v-5"></path><path d="M20 12V3"></path><path d="M2 14h4"></path><path d="M10 8h4"></path><path d="M18 16h4"></path>',
    'sliders-horizontal':'<path d="M21 4H14"></path><path d="M10 4H3"></path><circle cx="12" cy="4" r="2"></circle><path d="M21 12h-9"></path><path d="M8 12H3"></path><circle cx="10" cy="12" r="2"></circle><path d="M21 20h-5"></path><path d="M12 20H3"></path><circle cx="14" cy="20" r="2"></circle>',
    'layout-dashboard':'<rect x="3" y="3" width="7" height="9" rx="1"></rect><rect x="14" y="3" width="7" height="5" rx="1"></rect><rect x="14" y="12" width="7" height="9" rx="1"></rect><rect x="3" y="16" width="7" height="5" rx="1"></rect>',
    'clipboard-list':'<rect x="8" y="2" width="8" height="4" rx="1"></rect><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"></path><path d="M8 11h8"></path><path d="M8 16h8"></path>',
    'clipboard-plus':'<rect x="8" y="2" width="8" height="4" rx="1"></rect><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"></path><path d="M9 14h6"></path><path d="M12 11v6"></path>',
    'clipboard-check':'<rect x="8" y="2" width="8" height="4" rx="1"></rect><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"></path><path d="m9 14 2 2 4-4"></path>',
    'file-pen-line':'<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"></path><path d="M14 2v4a2 2 0 0 0 2 2h4"></path><path d="m10 18 6-6"></path><path d="m14 12 2 2"></path>',
    'file-check-2':'<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"></path><path d="M14 2v4a2 2 0 0 0 2 2h4"></path><path d="m9 15 2 2 4-4"></path>',
    'file-text':'<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"></path><path d="M14 2v4a2 2 0 0 0 2 2h4"></path><path d="M10 9H8"></path><path d="M16 13H8"></path><path d="M16 17H8"></path>',
    'receipt-text':'<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z"></path><path d="M8 7h8"></path><path d="M8 12h8"></path><path d="M8 17h5"></path>',
    'printer-check':'<path d="M6 9V2h12v7"></path><path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"></path><path d="M6 14h12v8H6z"></path><path d="m9 18 2 2 4-4"></path>',
    archive:'<rect x="3" y="3" width="18" height="4" rx="1"></rect><path d="M5 7v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7"></path><path d="M10 11h4"></path>',
    'archive-restore':'<rect x="3" y="3" width="18" height="4" rx="1"></rect><path d="M5 7v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7"></path><path d="m9 15 3-3 3 3"></path><path d="M12 12v7"></path>',
    'wallet-cards':'<rect x="3" y="5" width="18" height="14" rx="2"></rect><path d="M3 9h18"></path><path d="M7 15h.01"></path><path d="M11 15h4"></path>',
    wallet:'<path d="M19 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5"></path><path d="M18 12h.01"></path>',
    banknote:'<rect x="2" y="6" width="20" height="12" rx="2"></rect><circle cx="12" cy="12" r="3"></circle><path d="M6 12h.01"></path><path d="M18 12h.01"></path>',
    landmark:'<path d="M3 22h18"></path><path d="M6 18v-7"></path><path d="M10 18v-7"></path><path d="M14 18v-7"></path><path d="M18 18v-7"></path><path d="M12 2 3 7h18Z"></path>',
    'credit-card':'<rect x="2" y="5" width="20" height="14" rx="2"></rect><path d="M2 10h20"></path>',
    coins:'<circle cx="8" cy="8" r="6"></circle><path d="M18.09 10.37A6 6 0 1 1 10.34 18"></path><path d="M7 6h1v4"></path>',
    'circle-dollar-sign':'<circle cx="12" cy="12" r="10"></circle><path d="M16 8h-6a2 2 0 0 0 0 4h4a2 2 0 0 1 0 4H8"></path><path d="M12 18V6"></path>',
    calculator:'<rect x="4" y="2" width="16" height="20" rx="2"></rect><path d="M8 6h8"></path><path d="M8 10h.01"></path><path d="M12 10h.01"></path><path d="M16 10h.01"></path><path d="M8 14h.01"></path><path d="M12 14h.01"></path><path d="M16 14h.01"></path><path d="M8 18h.01"></path><path d="M12 18h.01"></path><path d="M16 18h.01"></path>',
    'arrow-down-circle':'<circle cx="12" cy="12" r="10"></circle><path d="M12 8v8"></path><path d="m8 12 4 4 4-4"></path>',
    'arrow-up-circle':'<circle cx="12" cy="12" r="10"></circle><path d="M12 16V8"></path><path d="m8 12 4-4 4 4"></path>',
    'arrow-down-to-line':'<path d="M12 3v14"></path><path d="m7 12 5 5 5-5"></path><path d="M5 21h14"></path>',
    'arrow-up-from-line':'<path d="M12 21V7"></path><path d="m7 12 5-5 5 5"></path><path d="M5 3h14"></path>',
    'arrow-left':'<path d="M19 12H5"></path><path d="m12 19-7-7 7-7"></path>',
    'arrow-right':'<path d="M5 12h14"></path><path d="m12 5 7 7-7 7"></path>',
    'arrow-left-right':'<path d="M8 3 4 7l4 4"></path><path d="M4 7h16"></path><path d="m16 21 4-4-4-4"></path><path d="M20 17H4"></path>',
    'chevron-down':'<path d="m6 9 6 6 6-6"></path>',
    'chevron-left':'<path d="m15 18-6-6 6-6"></path>',
    'chevron-right':'<path d="m9 18 6-6-6-6"></path>',
    bike:'<circle cx="5.5" cy="17.5" r="3.5"></circle><circle cx="18.5" cy="17.5" r="3.5"></circle><path d="M15 6h3l-3 7h-4l-3-5"></path><path d="M6 13h5"></path>',
    navigation:'<polygon points="3 11 22 2 13 21 11 13 3 11"></polygon>',
    'locate-fixed':'<line x1="2" x2="5" y1="12" y2="12"></line><line x1="19" x2="22" y1="12" y2="12"></line><line x1="12" x2="12" y1="2" y2="5"></line><line x1="12" x2="12" y1="19" y2="22"></line><circle cx="12" cy="12" r="7"></circle><circle cx="12" cy="12" r="3"></circle>',
    'map-pin':'<path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0Z"></path><circle cx="12" cy="10" r="3"></circle>',
    phone:'<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.11 4.2 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13 1 .36 1.97.7 2.9a2 2 0 0 1-.45 2.11L8.1 10a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.93.34 1.9.57 2.9.7A2 2 0 0 1 22 16.92Z"></path>',
    'phone-call':'<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.8 19.8 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.11 4.2 2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72"></path><path d="M14 2a8 8 0 0 1 8 8"></path><path d="M14 6a4 4 0 0 1 4 4"></path>',
    'message-circle':'<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"></path><path d="M8 12h.01"></path><path d="M12 12h.01"></path><path d="M16 12h.01"></path>',
    'message-square':'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"></path>',
    inbox:'<path d="M4 4h16l2 9v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6Z"></path><path d="M2 13h5l2 3h6l2-3h5"></path>',
    eye:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"></path><circle cx="12" cy="12" r="3"></circle>',
    'key-round':'<path d="M21 2l-2 2m-2 2-5.2 5.2"></path><circle cx="7.5" cy="16.5" r="4.5"></circle><path d="M15 8l2 2"></path>',
    'log-in':'<path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"></path><path d="m10 17 5-5-5-5"></path><path d="M15 12H3"></path>',
    'shield-cog':'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"></path><circle cx="12" cy="12" r="2.5"></circle><path d="M12 8.5v1"></path><path d="M12 14.5v1"></path><path d="M8.5 12h1"></path><path d="M14.5 12h1"></path>',
    'user-round':'<circle cx="12" cy="8" r="4"></circle><path d="M4 22a8 8 0 0 1 16 0"></path>',
    'user-round-check':'<circle cx="10" cy="8" r="4"></circle><path d="M2 22a8 8 0 0 1 14-5.3"></path><path d="m17 19 2 2 4-4"></path>',
    'map-pin-plus':'<path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0Z"></path><path d="M12 7v6"></path><path d="M9 10h6"></path>',
    'map-pinned':'<path d="M18 8c0 5-6 10-6 10S6 13 6 8a6 6 0 1 1 12 0Z"></path><circle cx="12" cy="8" r="2"></circle><path d="m3 20 6-3 6 3 6-3"></path>',
    history:'<path d="M3 12a9 9 0 1 0 3-6.7L3 8"></path><path d="M3 3v5h5"></path><path d="M12 7v5l3 2"></path>',
    'volume-2':'<path d="M11 5 6 9H2v6h4l5 4Z"></path><path d="M15 9a4 4 0 0 1 0 6"></path><path d="M18 6a8 8 0 0 1 0 12"></path>',
    'radio-tower':'<path d="M12 12h.01"></path><path d="M16.24 7.76a6 6 0 0 1 0 8.48"></path><path d="M7.76 7.76a6 6 0 0 0 0 8.48"></path><path d="M19.07 4.93a10 10 0 0 1 0 14.14"></path><path d="M4.93 4.93a10 10 0 0 0 0 14.14"></path><path d="M12 12v10"></path>',
    'badge-dollar-sign':'<path d="M3.85 8.62a4 4 0 0 1 4.78-4.77 4 4 0 0 1 6.74 0 4 4 0 0 1 4.78 4.78 4 4 0 0 1 0 6.74 4 4 0 0 1-4.78 4.78 4 4 0 0 1-6.74 0 4 4 0 0 1-4.78-4.78 4 4 0 0 1 0-6.75Z"></path><path d="M15 9h-5a2 2 0 0 0 0 4h4a2 2 0 0 1 0 4H9"></path><path d="M12 7v12"></path>',
    'bell-off':'<path d="M13.7 21a2 2 0 0 1-3.4 0"></path><path d="M18 8a6 6 0 0 0-8.2-5.6"></path><path d="M6.3 6.3A6 6 0 0 0 6 8c0 7-3 7-3 9h14"></path><path d="m2 2 20 20"></path>',
    'warranty':'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"></path><path d="m9 12 2 2 4-4"></path>',
    'message-square-text':'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"></path><path d="M8 8h8"></path><path d="M8 12h6"></path>',
    'messages-square':'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"></path><path d="M8 8h8"></path><path d="M8 12h6"></path>',
    'message-square-code':'<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2Z"></path><path d="m10 8-2 2 2 2"></path><path d="m14 8 2 2-2 2"></path>',
    users:'<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"></path><circle cx="9" cy="7" r="4"></circle><path d="M22 21v-2a4 4 0 0 0-3-3.87"></path><path d="M16 3.13a4 4 0 0 1 0 7.75"></path>',
    'user-cog':'<circle cx="9" cy="7" r="4"></circle><path d="M3 21v-2a4 4 0 0 1 4-4h2"></path><circle cx="17" cy="17" r="3"></circle><path d="M17 13v1"></path><path d="M17 20v1"></path><path d="M13 17h1"></path><path d="M20 17h1"></path>',
    'user-round-phone':'<circle cx="12" cy="8" r="4"></circle><path d="M4 22a8 8 0 0 1 16 0"></path><path d="M17 14c2 1 3 2 3 4"></path><path d="M20 18v3"></path>',
    'contact-round':'<path d="M16 2v4"></path><path d="M8 2v4"></path><rect x="3" y="4" width="18" height="18" rx="2"></rect><circle cx="12" cy="11" r="3"></circle><path d="M6 20a6 6 0 0 1 12 0"></path>',
    'building-2':'<path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18"></path><path d="M6 12H4a2 2 0 0 0-2 2v8"></path><path d="M18 9h2a2 2 0 0 1 2 2v11"></path><path d="M10 6h4"></path><path d="M10 10h4"></path><path d="M10 14h4"></path>',
    wrench:'<path d="M14.7 6.3a4 4 0 0 0-5 5L2 19l3 3 7.7-7.7a4 4 0 0 0 5-5l-2.8 2.8-2-2Z"></path>',
    gavel:'<path d="m14 13-7.5 7.5a2.1 2.1 0 0 1-3-3L11 10"></path><path d="m16 16 6-6"></path><path d="m8 8 6-6"></path><path d="m9 7 8 8"></path><path d="m21 11-8-8"></path>',
    'log-out':'<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path><path d="m16 17 5-5-5-5"></path><path d="M21 12H9"></path>',
    save:'<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2Z"></path><path d="M17 21v-8H7v8"></path><path d="M7 3v5h8"></path>',
    send:'<path d="m22 2-7 20-4-9-9-4Z"></path><path d="M22 2 11 13"></path>',
    'trash-2':'<path d="M3 6h18"></path><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"></path><path d="M10 11v6"></path><path d="M14 11v6"></path>',
    pencil:'<path d="M21.2 6.8 17.2 2.8a2 2 0 0 0-2.8 0L3 14.2V21h6.8L21.2 9.6a2 2 0 0 0 0-2.8Z"></path>',
    filter:'<path d="M22 3H2l8 9.46V19l4 2v-8.54Z"></path>',
    'list-filter':'<path d="M3 6h18"></path><path d="M7 12h10"></path><path d="M10 18h4"></path>',
    info:'<circle cx="12" cy="12" r="10"></circle><path d="M12 16v-4"></path><path d="M12 8h.01"></path>',
    activity:'<path d="M22 12h-4l-3 8-6-16-3 8H2"></path>',
    'refresh-cw':'<path d="M21 12a9 9 0 0 1-15.5 6.3L3 16"></path><path d="M3 21v-5h5"></path><path d="M3 12A9 9 0 0 1 18.5 5.7L21 8"></path><path d="M21 3v5h-5"></path>',
    'rotate-ccw':'<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"></path><path d="M3 3v5h5"></path>',
    'package-plus':'<path d="M16 16h6"></path><path d="M19 13v6"></path><path d="M21 10V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l1-.57"></path><path d="m3.3 7 8.7 5 8.7-5"></path><path d="M12 22V12"></path>',
    'package-check':'<path d="m16 16 2 2 4-4"></path><path d="M21 10V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l2-1.14"></path><path d="m3.3 7 8.7 5 8.7-5"></path><path d="M12 22V12"></path>',
    warehouse:'<path d="M22 8.35V20a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8.35a2 2 0 0 1 1.03-1.75l8-4.44a2 2 0 0 1 1.94 0l8 4.44A2 2 0 0 1 22 8.35Z"></path><path d="M6 18h12"></path><path d="M6 14h12"></path><path d="M6 10h12"></path>',
    'folder-plus':'<path d="M12 10v6"></path><path d="M9 13h6"></path><path d="M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9L9.6 3.9A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"></path>',
    'play-circle':'<circle cx="12" cy="12" r="10"></circle><path d="m10 8 6 4-6 4Z"></path>',
    'package-search':'<path d="M21 10V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l1-.57"></path><path d="m3.3 7 8.7 5 8.7-5"></path><path d="M12 22V12"></path><circle cx="18" cy="18" r="3"></circle><path d="m21 21-1.5-1.5"></path>',
    smartphone:'<rect x="7" y="2" width="10" height="20" rx="2"></rect><path d="M11 18h2"></path>',
    'monitor-smartphone':'<rect x="3" y="4" width="13" height="9" rx="2"></rect><path d="M8 21h5"></path><path d="M10.5 13v8"></path><rect x="17" y="10" width="4" height="9" rx="1"></rect>',
    camera:'<path d="M14.5 4 13 2h-2L9.5 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6a2 2 0 0 0-2-2Z"></path><circle cx="12" cy="12" r="3"></circle>',
    cpu:'<rect x="6" y="6" width="12" height="12" rx="2"></rect><path d="M9 1v3"></path><path d="M15 1v3"></path><path d="M9 20v3"></path><path d="M15 20v3"></path><path d="M20 9h3"></path><path d="M20 15h3"></path><path d="M1 9h3"></path><path d="M1 15h3"></path>',
    wifi:'<path d="M5 13a10 10 0 0 1 14 0"></path><path d="M8.5 16.5a5 5 0 0 1 7 0"></path><path d="M12 20h.01"></path><path d="M2 9a15 15 0 0 1 20 0"></path>',
    droplets:'<path d="M7 16.3c2.2 0 4-1.8 4-4C11 10 7 4 7 4s-4 6-4 8.3c0 2.2 1.8 4 4 4Z"></path><path d="M17 20c2.2 0 4-1.8 4-4 0-2.3-4-8.3-4-8.3S13 13.7 13 16c0 2.2 1.8 4 4 4Z"></path>',
    touchpad:'<rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="M3 12h18"></path><path d="M12 12v8"></path>',
    power:'<path d="M12 2v10"></path><path d="M18.4 6.6a9 9 0 1 1-12.8 0"></path>',
    mic:'<path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"></path><path d="M19 10v2a7 7 0 0 1-14 0v-2"></path><path d="M12 19v3"></path>',
    'scan-line':'<path d="M3 7V5a2 2 0 0 1 2-2h2"></path><path d="M17 3h2a2 2 0 0 1 2 2v2"></path><path d="M21 17v2a2 2 0 0 1-2 2h-2"></path><path d="M7 21H5a2 2 0 0 1-2-2v-2"></path><path d="M7 12h10"></path>',
    'shield-check':'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"></path><path d="m9 12 2 2 4-4"></path>',
    sparkles:'<path d="m12 3-1.9 5.8L4 11l6.1 2.2L12 19l1.9-5.8L20 11l-6.1-2.2Z"></path><path d="M5 3v4"></path><path d="M3 5h4"></path><path d="M19 17v4"></path><path d="M17 19h4"></path>',
    bot:'<path d="M12 8V4H8"></path><rect x="4" y="8" width="16" height="12" rx="3"></rect><path d="M2 14h2"></path><path d="M20 14h2"></path><path d="M9 13h.01"></path><path d="M15 13h.01"></path><path d="M9 17h6"></path>',
    blocks:'<rect x="3" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="14" width="7" height="7" rx="1"></rect><rect x="3" y="14" width="7" height="7" rx="1"></rect>',
    'chart-no-axes-combined':'<path d="M4 19V5"></path><path d="M4 19h16"></path><path d="M8 16v-5"></path><path d="M12 16V8"></path><path d="M16 16v-3"></path><path d="m8 11 4-3 4 5 4-7"></path>',
    'trending-up':'<polyline points="22 7 13.5 15.5 8.5 10.5 2 17"></polyline><polyline points="16 7 22 7 22 13"></polyline>',
    'shield-alert':'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10"></path><path d="M12 8v4"></path><path d="M12 16h.01"></path>',
    'book-check':'<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"></path><path d="M4 4.5A2.5 2.5 0 0 1 6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5z"></path><path d="m9 10 2 2 4-4"></path>',
    'calendar-clock':'<path d="M8 2v4"></path><path d="M16 2v4"></path><rect x="3" y="4" width="18" height="18" rx="2"></rect><path d="M3 10h18"></path><circle cx="16" cy="16" r="3"></circle><path d="M16 14.5V16l1 1"></path>',
    'clock-3':'<circle cx="12" cy="12" r="10"></circle><path d="M12 6v6l4 2"></path>',
    'moon-star':'<path d="M12 3a6 6 0 1 0 9 7 8 8 0 1 1-9-7"></path><path d="M19 3v4"></path><path d="M17 5h4"></path>',
    sun:'<circle cx="12" cy="12" r="4"></circle><path d="M12 2v2"></path><path d="M12 20v2"></path><path d="m4.93 4.93 1.41 1.41"></path><path d="m17.66 17.66 1.41 1.41"></path><path d="M2 12h2"></path><path d="M20 12h2"></path><path d="m6.34 17.66-1.41 1.41"></path><path d="m19.07 4.93-1.41 1.41"></path>',
    'external-link':'<path d="M15 3h6v6"></path><path d="M10 14 21 3"></path><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"></path>',
    'link':'<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path>',
    'minus-circle':'<circle cx="12" cy="12" r="10"></circle><path d="M8 12h8"></path>',
    handshake:'<path d="m11 17 2 2a2.8 2.8 0 0 0 4 0l3-3a2.8 2.8 0 0 0 0-4l-6-6a2.8 2.8 0 0 0-4 0l-.5.5"></path><path d="m3 12 4-4 4 4"></path><path d="M7 8v8"></path>',
    'hand-coins':'<path d="M11 15h2a2 2 0 0 0 0-4h-3c-.6 0-1.1.2-1.5.6L3 17"></path><path d="M7 21h8l6-6a2 2 0 0 0-2.8-2.8L16 14"></path><circle cx="16" cy="6" r="3"></circle>',
    'kanban-square':'<rect x="3" y="3" width="18" height="18" rx="2"></rect><path d="M8 7v10"></path><path d="M12 7v6"></path><path d="M16 7v8"></path>',
    "folder-tree": `<path d="M3 5h6l2 2h10v12H3z"/><path d="M3 10h18"/>`,
  "boxes": `<path d="M2.97 12.92 12 17.5l9.03-4.58"/><path d="M12 22V12"/><path d="m7.5 4.27 9 4.5"/><path d="m16.5 4.27-9 4.5"/><path d="M3 8.77 12 4l9 4.77v10.46L12 24 3 19.23Z"/>`,
  "shopping-cart": `<circle cx="8" cy="21" r="1"/><circle cx="19" cy="21" r="1"/><path d="M2.05 2.05h2l2.66 12.42a2 2 0 0 0 2 1.58h9.78a2 2 0 0 0 1.95-1.57l1.65-7.43H5.12"/>`,
  "repeat": `<path d="m17 2 4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="m7 22-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>`,
  'store': '<path d="m2 7 2-4h16l2 4"/><path d="M4 7v13h16V7"/><path d="M9 20v-7h6v7"/><path d="M2 7h20"/>',
};
  const A={
    'list-checks':'clipboard-list','printer':'printer-check','calendar-range':'calendar-clock','circle-check-big':'check-circle',
    'user-plus':'users','users-round':'users','user-check':'user-round-check','user-round-plus':'users','user-round-search':'search',
    'megaphone':'bell-ring','undo-2':'rotate-ccw','database-backup':'archive-restore','database':'archive','database-zap':'archive-restore',
    'file-plus-2':'clipboard-plus','newspaper':'file-text','bar-chart-3':'chart-no-axes-combined','life-buoy':'circle-help',
    'zap':'activity','thumbs-up':'check-circle','thumbs-down':'circle-x','calendar-plus':'calendar-clock','calendar-plus-2':'calendar-clock',
    'circle-plus':'plus-circle','file-down':'arrow-down-to-line','download':'arrow-down-to-line','file-up':'arrow-up-from-line','upload-cloud':'arrow-up-from-line',
    'braces':'file-text','construction':'wrench','scan-search':'search-check','truck':'bike','shopping-bag':'shopping-cart',
    'circle-help':'info','arrow-up':'arrow-up-circle','triangle-alert':'badge-alert','alert-triangle':'badge-alert','circle-alert':'badge-alert','siren':'bell-ring',
    'message-square-more':'message-square-text','message-circle-more':'message-circle','message-square-plus':'message-square-text','message-square-cog':'message-square-text','message-square-lock':'message-square-text','message-square-share':'send',
    'star':'sparkles','check-check':'check-circle-2','map':'map-pin','globe-2':'map-pin','lock-keyhole':'shield-check','lock':'shield-check','copy':'clipboard-list','image':'camera',
    'badge-help':'info','circle-x':'x','circle-dashed':'activity','plug-zap':'activity','stethoscope':'wrench','calendar-days':'calendar-clock','percent':'badge-percent','layout-grid':'layout-dashboard',
    'phone-incoming':'phone-call','gauge':'activity','package-open':'package-plus','barcode':'scan-line','list-plus':'clipboard-plus','sheet':'file-text','clipboard-copy':'clipboard-list','pencil-line':'pencil','pen-line':'pencil',
    'power-off':'power','loader-circle':'refresh-cw','shield-plus':'shield-check','shield-x':'shield-alert','file-chart-column-increasing':'chart-no-axes-combined','message-circle-star':'message-circle','banknote-arrow-up':'arrow-up-circle',
    'notebook-text':'file-text','notebook-pen':'file-pen-line','arrow-up-left':'arrow-up-circle','table-properties':'clipboard-list','git-compare-arrows':'arrow-left-right','shield':'shield-check','send-horizontal':'send',
    'package-minus':'package-plus','scroll-text':'file-text','list':'clipboard-list','file-clock':'calendar-clock','pause-circle':'clock-3','message-circle-warning':'message-circle','brain-circuit':'bot','workflow':'kanban-square',
    'rotate-ccw-key':'rotate-ccw','panels-top-left':'layout-dashboard','calendar-cog':'calendar-clock','rocket':'send','briefcase-business':'building-2','radio':'radio-tower','bot-message-square':'bot','image-check':'camera','circle-stop':'x','route':'navigation',
    'app-window':'layout-dashboard','badge':'badge-check','crown':'sparkles','flask-conical':'activity','images':'camera','layers-3':'boxes','palette':'sparkles','scale':'arrow-left-right','square':'layout-grid'
  };
  function choose(name){
    if(A[name] && I[A[name]]) return I[A[name]];
    if(I[name]) return I[name];
    if(/print/.test(name)) return I['printer-check'];
    if(/archive/.test(name)) return I.archive;
    if(/search|filter/.test(name)) return I.search;
    if(/money|bank|wallet|cash|coin|card|dollar/.test(name)) return I.banknote;
    if(/check|done|success/.test(name)) return I['check-circle'];
    if(/phone|call/.test(name)) return I.phone;
    if(/user|person|people/.test(name)) return I.users;
    if(/bike|courier|delivery/.test(name)) return I.bike;
    if(/trash|delete/.test(name)) return I['trash-2'];
    if(/edit|pen|pencil/.test(name)) return I.pencil;
    if(/message|sms/.test(name)) return I['message-circle'];
    if(/setting|tool|sliders|cog/.test(name)) return I.settings;
    if(/alert|warning|help/.test(name)) return I.info;
    if(/calendar|date|clock/.test(name)) return I['calendar-clock'];
    if(/file|document|receipt|list|note/.test(name)) return I['file-text'];
    if(/package|box|inventory/.test(name)) return I['package-plus'];
    return I.info;
  }
  function createIcons(root=document){
    root.querySelectorAll('[data-lucide]').forEach(el=>{
      const name=el.getAttribute('data-lucide')||'';
      if(el.dataset.localIcon==='1' && el.dataset.iconName===name)return;
      el.innerHTML=`<svg ${iconAttrs}>${choose(name)}</svg>`;
      el.classList.add('app-icon');
      el.dataset.localIcon='1';
      el.dataset.iconName=name;
    });
  }
  window.lucide={createIcons};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',()=>createIcons());else createIcons();
})();
