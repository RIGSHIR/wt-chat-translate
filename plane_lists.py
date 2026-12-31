# -*- coding: utf-8 -*-
"""苏系（USSR 科技树）全部机型 FM 名单。与 _fm_list.txt 交集后批量拆包。"""
SU = """
i-15_1934 i-15_1935 i-15_1935_moscow i-153_m62 i-153p i-15bis i-15bis_krasnolutsky
i-16_chung_28 i-16_type10 i-16_type17 i-16_type18 i-16_type24 i-16_type27 i-16_type28 i-16_type5
i_180 i_180_event01 i_180_event02 i_180_event03 i_180_event04 i_185_m71_standard i_185_m82 i_29
itp-m1 mig_3_series_1_15 mig_3_series_1_15_bk_pod mig_3_series_34 mig_3_series_pod
lagg_3_8 lagg_gu-37 lagg-3-1 lagg-3-11 lagg-3-23 lagg-3-29 lagg-3-34 lagg-3-35 lagg-3-4 lagg-3-66 lagg-3-8 lagg-i-301
yak-1_early yak_1_pf yak-1b yak-2_kabb yak-3 yak-3_early yak-3_vk107 yak-3p yak-3t yak-4 yak-7b
yak-9 yak-9b yak-9k yak-9m yak-9p yak-9t yak-9u yak-9ut yak_3u
la-5_type37_early la-5f_type_39 la-5fn la-7 la-7b-20 la-9 la-11 la-15 la_174 la_200_toriy
mig-9 mig-9_ussr mig-15 mig-15_ns23 mig-15bis_ish mig-17 mig-17f mig-17p_lim_5p
mig-19 mig-19s mig-19j_6a
mig-21_f13 mig-21_pfm mig-21_s mig-21_smt mig-21_bis mig-21_bis_lazur mig-21_bison mig_21_2000_iaf mig_21_bis_finland
mig_23m mig_23ml mig_23mla mig_23mld mig_23mf mig_23bn mig_25pd mig_27k mig_27m
mig_29_9_12g mig_29_9_13 mig_29kr_9_41r mig_29smt_9_19 mig_35
su-2_m82 su-2_mv5 su-2_tss1 su-6_am42 su-6_am42_23 su-6_m71 su_6_single su-8 su-9 su-11
su-7b su-7bkl su-7bmk su_15tm su_17m2 su_17m4 su_22m3 su_22m4 su_22um3k su_24m
su_25 su_25_558arz su_25k su_25sm3 su_25t su_25tm su_27 su_27sm
su_30mk2v_venezuela su_30mkk su_30mkm su_30sm su_30sm2 su_33 su_34 su_35s
yak-15 yak-17 yak-23 yak-28b yak-30d yak-38 yak-38m yak_130_early yak_141
il_2_1941 il_2_37_1943 il_2_m82 il_2m_1943 il-2i il-2m il-2m_mstitel il-10 il-10_1946 il_28 il_28sh il-4 il_8
pe-2-1 pe-2-110 pe-2-205 pe-2-31 pe-2-359 pe-2-83 pe-3 pe-3_bis pe-3_early pe-8_m82
er-2_ach30b_early er-2_m105_mv3 er-2_m105_tat er-2_m105r_lu2b er-2_m105r_tat
sb_2m_100 sb_2m_103c sb_2m_103u_mv3 sb_2m_105 tb_3_m17_32 tu-1 tu-2 tu-2_early tu-2_postwar tu-2_postwar_late tu_4 tu_14t
po-2 po-2_nw po-2m po_2op_event mbr-2 kor_1 kor_2 be_6 li-2 li-2_1938 tis_ma tandem_mai
p-39k_1 p-39n p-39q_15 p-39q_25 p-39q_5 p-47d_ussr p-63a-5 p-63a-10 p-63c-5
hurricanemkii hurricanemkii_ussr spitfire_ix spitfire_ix_cw spitfire_ix_early spitfire_ix_lf_c
pby-5a pb4y-2 b_25j_20 a_20g hampden_tbmk1_ussr_utk1 hp52_hampden_tbmk1_ussr_utk1
mi_4av mi_8tb mi_8tv mi_8amtsh mi_8amtsh_vn mi_24a mi_24p mi_24v mi-35 mi_35m mi_35p mi_35m_pakistan
mi_28a_sweden mi_28n mi_28nm ka_29 ka_50 ka_52 mi_24p_german super_hind_mk3
s_199 nt_tu_95m nt_b_52h
""".split()

"""中系（China 科技树）全部机型。"""
CN = """
i-153_m62 i-16_chung_28 i-16_type5 i-16_type10 i-16_type17
lagg-3-11 la-9 la-11 yak-9ut
mig-9 mig-15bis_ish mig-17p_lim_5p mig-19j_6a
j5n1 j6b j6k1 j7w1 j8m1
j_7_mk2 j_7d j_7e j_8b j_8f j_10a j_10c j_11 j_11a j_11b j_15 j_15t j_16 j_35
jh_7 jh_7a jh_7a2 jf_17 fc_20_bis
q_5_early q_5a q_5d q_5l a_5c a5m4
h_75m_china p-40c_china p-47d_16_re p-47d_22_re p-47d_23_re p-51c-11-nt_china p-51d-5 p-51d-20-na
f_47n_25_re_china f-80a f-84g f-86f-25 f-86f-40_japan f-100a_china f_16a_block_72v_china
f_5e_aidc f_5e_fcu_thailand mirage_2000_5ei
db_3a_china gladiator_mk1_china cw_21 v_11g v_12d
tu-2_postwar tu-2_postwar_late tu-4 il-10_1946 il_28 il-2m_mstitel sb_2m_103u_mv3 pb4y-2_china b_25j_20
ki_27_otsu ki_43_3_ko ki_44_2_hei ki_61_1a_otsu ki_84_hei a6m2_n_zero
z_9w z_9wa z_10 z_10a z_10me z_11wa z_19 z_19e sa_342l_china
h6k4 quing_6
""".split()
