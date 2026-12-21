import QtQuick
import PrismQML
import QtQuick as QQ

Item {
    id: root
    property var backend

    readonly property color accentBlue: "#0f63ac"

    Connections {
        target: backend

        function onNotifySuccess(title, content) {
            NotificationManager.infoBar.success(root, title, content, undefined, NotificationManager.posTop)
        }
        function onNotifyError(title, content) {
            NotificationManager.infoBar.error(root, title, content, undefined, NotificationManager.posTop)
        }
        function onNotifyInfo(title, content) {
            NotificationManager.infoBar.info(root, title, content, undefined, NotificationManager.posTop)
        }
        function onListReset() {
            versionList.currentIndex = -1
        }
        function onActiveTabChanged() {
            tabControl.currentIndex = backend.activeTab === "dev" ? 1 : 0
        }
    }

    Component.onCompleted: {
        if (backend)
            backend.loadInitialVersions()
    }

    MessageBox {
        id: switchDialog
        title: "确认切换版本"
        content: "确定要切换到以下版本吗？\n\n" + backend.selectedName
                 + "\n\n注意: 切换版本会丢失所有未提交的更改。"
        confirmText: "确定"
        cancelText: "取消"
        onAccepted: backend.switchVersion(backend.selectedIndex)
    }

    PageHeader {
        id: header
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        currentText: "版本管理"
    }

    ScrollArea {
        id: scroll
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: header.bottom
        anchors.bottom: parent.bottom
        padding: 16

        Column {
            id: contentColumn
            width: scroll.width - scroll.padding * 2
            height: scroll.height - scroll.padding * 2
            spacing: 20

            // ==================== 版本管理设置 ====================
            Card {
                id: settingsCard
                width: parent.width
                autoHeight: true

                Column {
                    width: parent.width
                    spacing: 12

                    Label {
                        type: Enums.label.type_body_strong
                        text: "ComfyUI 版本管理"
                    }

                    SwitchRow {
                        text: "启用代理"
                        checked: backend.proxyEnabled
                        onToggled: (checked) => {
                            backend.proxyEnabled = checked
                        }
                    }

                    Row {
                        width: parent.width
                        spacing: 10

                        Label {
                            height: 32
                            verticalAlignment: Text.AlignVCenter
                            text: "源选择:"
                        }

                        ComboBox {
                            width: 260
                            height: 32
                            model: backend.sourceNames
                            currentIndex: backend.sourceIndex
                            onActivated: (index) => {
                                backend.setSourceIndex(index)
                            }
                        }

                        Button {
                            id: infoButton
                            height: 32
                            style: Enums.button.style_transparent
                            icon: "Info"
                            text: ""
                            toolTipText: "当前源: " + backend.sourceUrl
                                         + "\nComfyUI 状态: " + backend.statusText
                        }

                        Button {
                            id: refreshButton
                            height: 32
                            icon: "ArrowSync"
                            text: "刷新"
                            enabled: !backend.busy
                            onClicked: backend.refreshVersions()
                        }
                    }
                }
            }

            // ==================== 可用版本 ====================
            Card {
                id: versionCard
                width: parent.width
                // 高度 = 撑满剩余空间（视口高 - 上方设置卡 - 间距）
                preferredHeight: Math.max(280,
                                          contentColumn.height - settingsCard.height
                                          - contentColumn.spacing)

                Column {
                    id: versionColumn
                    width: parent.width
                    height: parent.height
                    spacing: 12

                    Label {
                        id: versionsTitle
                        type: Enums.label.type_body_strong
                        text: "可用版本"
                    }

                    Item {
                        id: versionToolbar
                        width: parent.width
                        height: 50

                        SegmentedControl {
                            id: tabControl
                            anchors.left: parent.left
                            anchors.verticalCenter: parent.verticalCenter
                            items: [
                                { key: "stable", text: "稳定版" },
                                { key: "dev", text: "开发版" }
                            ]
                            currentIndex: backend.activeTab === "dev" ? 1 : 0
                            onItemClicked: (index, byUser) => {
                                backend.setTab(tabControl.items[index].key)
                            }
                        }

                        Button {
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            height: 50
                            style: Enums.button.style_primary
                            icon: "ArrowSwap"
                            text: backend.busy ? "处理中..." : "切换版本"
                            enabled: !backend.busy && backend.selectedIndex >= 0
                            onClicked: switchDialog.open()
                        }
                    }

                    Rectangle {
                        width: parent.width
                        // 撑满“可用版本”卡片剩余高度
                        height: Math.max(160,
                                         versionColumn.height - versionsTitle.height
                                         - versionToolbar.height
                                         - versionColumn.spacing * 2)
                        radius: 5
                        color: Enums.surfaceColor
                        border.color: Enums.borderColor
                        border.width: 1
                        clip: true

                        QQ.ListView {
                            id: versionList
                            anchors.fill: parent
                            anchors.margins: 2
                            clip: true
                            model: backend.versionModel
                            spacing: 1

                            delegate: Rectangle {
                                id: versionRow
                                required property int index
                                required property string commitId
                                required property string date
                                required property string text
                                required property bool isCurrent

                                readonly property int commitWidth: 150
                                readonly property int dateWidth: 140
                                // 界面宽度不足 1024 时，把日期移到 Commit 下方
                                readonly property bool compact: root.width < 1024
                                // 宽屏时窗口继续变窄则依次隐藏 Commit、日期列
                                readonly property bool showCommit: versionRow.compact
                                                                    || versionList.width >= 570
                                readonly property bool showDate: !versionRow.compact
                                                                  && versionList.width >= 420
                                readonly property int rowHeight: versionRow.compact ? 64 : 55

                                width: versionList.width
                                height: rowHeight
                                color: index === versionList.currentIndex
                                       ? Qt.rgba(Enums.accentColor.r, Enums.accentColor.g, Enums.accentColor.b, 0.18)
                                       : (rowHover.hovered ? Enums.hoverColor : "transparent")

                                HoverHandler {
                                    id: rowHover
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: {
                                        versionList.currentIndex = index
                                        backend.setSelectedIndex(index)
                                    }
                                }

                                Rectangle {
                                    width: 3
                                    height: parent.height - 12
                                    anchors.left: parent.left
                                    anchors.leftMargin: 4
                                    anchors.verticalCenter: parent.verticalCenter
                                    radius: 1.5
                                    visible: index === versionList.currentIndex
                                    color: Enums.accentColor
                                }

                                Row {
                                    id: versionInfoRow
                                    anchors.left: parent.left
                                    anchors.leftMargin: 14
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: versionList.width - 90
                                    spacing: 0
                                    clip: true

                                    // 窄屏：日期显示在蓝色 Commit 下方，减少横向挤压
                                    Column {
                                        visible: versionRow.compact
                                        width: versionRow.commitWidth
                                        spacing: 0

                                        Label {
                                            width: parent.width
                                            height: 24
                                            verticalAlignment: Text.AlignVCenter
                                            elide: Text.ElideRight
                                            type: Enums.label.type_body_strong
                                            customTextColor: root.accentBlue
                                            text: "Commit: " + commitId

                                            MouseArea {
                                                anchors.fill: parent
                                                cursorShape: Qt.PointingHandCursor
                                                onClicked: backend.openCommitUrl(commitId)
                                            }
                                        }

                                        Label {
                                            width: parent.width
                                            height: 22
                                            verticalAlignment: Text.AlignVCenter
                                            elide: Text.ElideRight
                                            type: Enums.label.type_caption
                                            text: date
                                        }
                                    }

                                    Label {
                                        width: versionRow.commitWidth
                                        visible: !versionRow.compact && versionRow.showCommit
                                        height: 55
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                        type: Enums.label.type_body_strong
                                        customTextColor: root.accentBlue
                                        text: "Commit: " + commitId

                                        MouseArea {
                                            anchors.fill: parent
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: backend.openCommitUrl(commitId)
                                        }
                                    }

                                    Label {
                                        width: versionRow.dateWidth
                                        visible: !versionRow.compact && versionRow.showDate
                                        height: 55
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                        type: Enums.label.type_caption
                                        text: date
                                    }

                                    Label {
                                        width: versionInfoRow.width
                                               - (versionRow.compact
                                                  ? versionRow.commitWidth
                                                  : (versionRow.showCommit
                                                     ? versionRow.commitWidth : 0)
                                                    + (versionRow.showDate
                                                       ? versionRow.dateWidth : 0))
                                               - 56
                                        height: 55
                                        verticalAlignment: Text.AlignVCenter
                                        elide: Text.ElideRight
                                        text: versionRow.text
                                    }

                                    Label {
                                        height: 55
                                        verticalAlignment: Text.AlignVCenter
                                        type: Enums.label.type_body_strong
                                        customTextColor: Enums.accentColor
                                        visible: isCurrent
                                        text: "[当前]"
                                    }
                                }
                            }
                        }

                        Label {
                            anchors.centerIn: parent
                            visible: versionList.count === 0
                            type: Enums.label.type_caption
                            text: backend.busy ? "正在获取版本信息..." : "暂无版本信息，请点击刷新"
                        }
                    }
                }
            }
        }
    }
}
