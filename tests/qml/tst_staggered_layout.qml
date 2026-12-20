import EUI 1.0
import QtQuick 2.15
import QtTest 1.2

TestCase {
    id: testCase

    function test_bounds() {
        const layout = createTemporaryObject(tiles, testCase)
        layout.columns = 0
        layout.spacing = -2
        compare(layout.columns, 1)
        compare(layout.spacing, 0)
        layout.columns = 120
        layout.spacing = Infinity
        compare(layout.columns, 64)
        compare(layout.spacing, 0)
    }

    function test_resizeAndReplace() {
        const layout = createTemporaryObject(tiles, testCase)
        tryCompare(layout, "implicitHeight", 282)
        compare(layout.items.itemAt(0).width, 306)
        compare(layout.items.itemAt(5).x, 318)
        compare(layout.items.itemAt(5).y, 162)
        layout.width = 624
        tryCompare(layout.items.itemAt(0), "width", 200)
        layout.items.model = [0, 80, 60, 40, 90]
        tryCompare(layout.items.itemAt(1), "x", 0)
        tryCompare(layout, "implicitHeight", 142)
        layout.items.itemAt(3).visible = false
        tryCompare(layout, "implicitHeight", 90)
        layout.items.itemAt(1).height = 120
        tryCompare(layout, "implicitHeight", 120)
        layout.items.model = []
        tryCompare(layout, "implicitHeight", 0)
    }

    visible: true
    when: windowShown
    name: "EUIStaggeredLayout"

    Component {
        id: tiles

        EStaggeredLayout {
            property alias items: repeater

            width: 942

            Repeater {
                id: repeater

                model: [90, 150, 110, 180, 120, 80]

                Item {
                    height: modelData
                }
            }
        }
    }
}
